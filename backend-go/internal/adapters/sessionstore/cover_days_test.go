package sessionstore

import (
	"fmt"
	"testing"
)

// at sets the clock that this test's own database reads.
func (f coverFixture) at(date string) {
	f.t.Helper()
	for _, clock := range []string{"statement_timestamp", "clock_timestamp"} {
		f.exec(fmt.Sprintf(`CREATE SCHEMA IF NOT EXISTS set_clock;
			DO $do$ BEGIN EXECUTE format('CREATE FUNCTION set_clock.%[1]s() RETURNS timestamptz LANGUAGE sql STABLE AS $$ SELECT pg_catalog.%[1]s()+%%L::interval $$',
			 '%[2]s'::timestamptz-pg_catalog.statement_timestamp()); END $do$`, clock, date))
	}
	f.exec(`DO $do$ BEGIN EXECUTE format('ALTER DATABASE %I SET search_path=set_clock,pg_catalog,public',current_database()); END $do$`)
	f.pool.Reset()
	if off := f.one(fmt.Sprintf(`SELECT abs(extract(epoch FROM statement_timestamp()-'%s'::timestamptz))::float8`, date)); off > 600 {
		f.t.Fatalf("the clock is %v s off", off)
	}
}

// The app promises 60 days for audio that waits for a payment, and our hold keeps the file that long.
// Without a hold the bucket deletes it, so it closes shortly before. The dates are on either side of
// the bucket's change to seven days.
func TestAFileUnderOurHoldIsTranscribedForSixtyDays(t *testing.T) {
	for date, days := range map[string][2]string{
		"2026-12-26 12:00+00": {"13 days 19 hours", "13 days 21 hours"},
		"2027-01-12 12:00+00": {"6 days 19 hours", "6 days 21 hours"},
	} {
		for _, tc := range []struct {
			age          string
			held, sealed bool
			opens        bool
		}{
			{days[0], false, false, true},
			{days[1], false, false, false},
			{days[1], false, true, false},
			{"30 days", false, false, false},
			{"30 days", true, false, true},
			{"30 days", true, true, true},
			{"59 days", true, false, true},
			{"59 days", true, true, true},
		} {
			t.Run(fmt.Sprintf("%.10s/%s, held %t, sealed %t", date, tc.age, tc.held, tc.sealed), func(t *testing.T) {
				f := newCoverFixture(t)
				admitRecording(t, f.Store, "owner", 1000, 40)
				f.expire("owner")
				f.at(date)
				f.exec(`UPDATE session_chunks SET received_at=statement_timestamp()-$1::interval,allowance_deadline=statement_timestamp()-$1::interval+interval '6 days',
					settled_at=statement_timestamp()-$1::interval+interval '6 days',
					object_generation=(extract(epoch FROM statement_timestamp()-$1::interval)*1000000)::bigint`, tc.age)
				if tc.sealed { // Go itself took every epoch since
					reopenCases["an epoch Go continued"](f)
				}
				f.bucket.held = tc.held
				got := f.release("paid", fullCover, false)
				if !tc.opens {
					if got.Chunks != 0 || got.Gone != 1 {
						t.Fatalf("release = %+v", got)
					}
					return
				}
				if got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
					t.Fatalf("release = %+v", got)
				}
				if done := f.transcribe(5); done != 1 {
					t.Fatalf("transcribed %d", done)
				}
			})
		}
	}
}
