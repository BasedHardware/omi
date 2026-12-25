package sessionstore

import (
	"testing"
	"time"
)

// reopenCases are the two kinds of expired audio that only a covered release brings back.
var reopenCases = map[string]func(coverFixture){
	"an epoch Go continued": func(f coverFixture) {
		f.exec(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',2);` + goReceipt(2, true) + ";" + goReceipt(3, true))
	},
	"an old copy under a hold": func(f coverFixture) {
		f.bucket.held = true
		f.exec(`UPDATE session_chunks SET object_generation=(extract(epoch FROM clock_timestamp()-interval '40 days')*1000000)::bigint`)
	},
}

// A repeat is set aside once and stays visible and stored. An operator can give it back.
func TestReopenedAudioThatIsAlreadyRecordedIsSetAside(t *testing.T) {
	for name, reopen := range reopenCases {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("c", recording(900, span{900, 1100}))
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			reopen(f)
			if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "none", Recorded: 1, RecordedSeconds: 40}) {
				t.Fatalf("release = %+v", got)
			}
			if kept := f.one(`SELECT count(*) FROM session_chunks c WHERE object_uri IS NOT NULL AND staging_purge_at IS NULL AND ` + setAside); kept != 1 {
				t.Fatal("the repeat is not kept and visible")
			}
			if got := f.release("later", fullCover, false); got != (PaidRelease{State: "none"}) {
				t.Fatalf("later = %+v", got)
			}
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":0}'`)
			if got := f.release("given back", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
				t.Fatalf("given back = %+v", got)
			}
		})
	}
}

func TestReopenedAudioWithMoreThanTenNewSecondsIsReleased(t *testing.T) {
	for name, reopen := range reopenCases {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("c", recording(900, span{900, 1029}))
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			reopen(f)
			if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
				t.Fatalf("release = %+v", got)
			}
		})
	}
}

// sentAgain adds a transcribed cut of the first expired chunk under another key.
func (f coverFixture) sentAgain() {
	f.t.Helper()
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,kind,state,capture_start_s,capture_end_s,metadata)
		SELECT uid,'again',session_id,'external_upload','complete',capture_start_s,capture_end_s,metadata FROM session_chunks WHERE uid='owner' AND capture_start_s=1000`)
}

// Left as expired, the phone would send it again and it would be transcribed once more.
func TestAudioSentAgainAndAlreadyRecordedIsSetAside(t *testing.T) {
	f := newCoverFixture(t)
	f.conversation("c", recording(900, span{900, 1100}))
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.sentAgain()
	admitRecording(t, f.Store, "owner", 5000, 40)
	if got := f.release("other audio first", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
	if got := f.release("then the repeat", fullCover, false); got != (PaidRelease{State: "none", Recorded: 1, RecordedSeconds: 40}) {
		t.Fatalf("second = %+v", got)
	}
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":0}' WHERE metadata ? 'already_recorded'`)
	if got := f.release("given back", fullCover, false); got.Reopened != 1 || got.SentAgain != 0 {
		t.Fatalf("given back = %+v", got)
	}
}

// Nothing is set aside for a phone to wait on when its stored copy is gone.
func TestARepeatWithoutItsCopyIsNotSetAside(t *testing.T) {
	for name, again := range map[string]bool{"expired": false, "expired and sent again": true} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("c", recording(900, span{900, 1100}))
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			if again {
				f.sentAgain()
			}
			f.bucket.changed[clipKey(1000)] = 0
			if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "none", Gone: 1}) {
				t.Fatalf("release = %+v", got)
			}
		})
	}
}

// copies adds n expired chunks a day apart, as admitRecording's chunk at 1000 s, whose copies were
// written age ago, a second apart, the first one latest.
func (f coverFixture) copies(prefix string, n int, age string) {
	f.t.Helper()
	f.exec(`INSERT INTO session_chunks SELECT (jsonb_populate_record(c,jsonb_build_object('chunk_key',$1::text||lpad(n::text,63,'0'),
 'capture_start_s',1000+n*86400.0,'capture_end_s',1001+n*86400.0,'object_generation',
 (extract(epoch FROM clock_timestamp()-$3::interval-n*interval '1 second')*1000000)::bigint))).*
 FROM session_chunks c,generate_series(1,$2::int) n WHERE c.capture_start_s=1000`, prefix, n, age)
}

// A call looks up a bounded number of copies. The next one starts behind those that are gone.
func TestMissingCopiesHoldUpAReleaseForOneCallOnly(t *testing.T) {
	for name, tc := range map[string]struct {
		age     string
		checks  int
		waiting int64 // of the first call
		unread  int64
	}{
		"recent":               {"1 day", callChecks, 10, 0},
		"old, held at the end": {"40 days", oldChecks, 0, 10},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 1)
			last := tc.checks + 10
			f.copies("a", last, tc.age)
			f.expireThrough("owner", 1e12)
			f.exec(`DELETE FROM session_chunks WHERE capture_start_s=1000`)
			f.bucket.held = true
			f.bucket.lost, f.bucket.kept = "a", last
			first := f.release("one", fullCover, false)
			if first.Gone != int64(tc.checks) || first.Chunks != 0 || first.OverLimit != tc.waiting || first.NotConsidered != tc.unread || f.bucket.lookups != tc.checks {
				t.Fatalf("first = %+v after %d lookups", first, f.bucket.lookups)
			}
			if got := f.release("two", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 1, Reopened: 1, Gone: 9}) {
				t.Fatalf("second = %+v", got)
			}
		})
	}
}

// An owner with 100,000 chunks, 10,000 of them expired on as many days, costs one call 512
// look-ups and 40 queries for recordings.
func TestAReleaseOfALargeOwnerIsBounded(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 1)
	f.copies("a", 5000, "1 day")
	f.copies("b", 5000, "40 days")
	f.expireThrough("owner", 1e12)
	f.exec(`UPDATE session_chunks SET state='complete',allowance_deadline=NULL WHERE capture_start_s=1000`)
	f.exec(`INSERT INTO session_chunks SELECT (jsonb_populate_record(c,jsonb_build_object('chunk_key','c'||lpad(n::text,63,'0'),
 'capture_start_s',1400+n*864.0,'capture_end_s',1401+n*864.0))).* FROM session_chunks c,generate_series(1,90000) n WHERE c.capture_start_s=1000`)
	f.exec(`ANALYZE session_chunks`)
	start := time.Now()
	got := f.release("one", fullCover, false)
	t.Logf("%v", time.Since(start))
	if got.Reopened != 40 || got.Reopened+got.OverLimit != 5000+oldChecks || got.NotConsidered != 5000-oldChecks || f.bucket.lookups != 512 {
		t.Fatalf("release = %+v after %d lookups", got, f.bucket.lookups)
	}
}
