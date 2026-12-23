package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type coverFixture struct {
	*Store
	t *testing.T
}

func newCoverFixture(t *testing.T) coverFixture {
	t.Helper()
	s, _ := testStore(t)
	raw, err := os.ReadFile("../sessionprivacy/migrations/005_refused_staging.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), string(raw)); err != nil {
		t.Fatal(err)
	}
	b := docstoretest.Open(t)
	for _, uid := range []string{"owner", "neighbour"} {
		if _, err := b.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: time.Date(2026, 12, 22, 15, 0, 0, 0, time.UTC)}}
	return coverFixture{Store: s, t: t}
}

func (f coverFixture) exec(query string, args ...any) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), query, args...); err != nil {
		f.t.Fatal(err)
	}
}

func (f coverFixture) one(query string) (n float64) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), query).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

func (f coverFixture) release(key string, claim session.AllowanceClaim, dryRun bool) PaidRelease {
	f.t.Helper()
	claim.Period = "2026-12"
	got, err := f.ReleasePaid(f.t.Context(), "owner", key, &claim, dryRun)
	if err != nil {
		f.t.Fatal(err)
	}
	return got
}

func (f coverFixture) due() []string {
	f.t.Helper()
	owners, err := f.CoverDue(f.t.Context(), 10)
	if err != nil {
		f.t.Fatal(err)
	}
	return owners
}

// expire runs out the hold of the owner's recording at 1000 s and lets the worker's own claim fail it.
func (f coverFixture) expire(uid string) {
	f.t.Helper()
	f.exec(`UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 hour' WHERE state='pending' AND uid=$1 AND capture_start_s=1000`, uid)
	if leases, err := f.Claim(f.t.Context(), session.GPU, 1, 120, time.Minute); err != nil || len(leases) != 0 {
		f.t.Fatalf("claimed held audio: %+v %v", leases, err)
	}
}

func (f coverFixture) transcribe(speech float64) int {
	f.t.Helper()
	f.exec(`UPDATE session_chunks SET ready_at=statement_timestamp() WHERE state='pending' AND ready_at<'infinity' AND allowance_deadline IS NULL`)
	n := 0
	for {
		leases, err := f.Claim(f.t.Context(), session.GPU, 5, 120, time.Minute)
		if err != nil {
			f.t.Fatal(err)
		}
		if len(leases) == 0 {
			return n
		}
		n += len(leases)
		if err := f.queue.Tenant(f.t.Context(), leases[0].Chunk.UID, func(sc *queue.Scope) error {
			for _, held := range leases {
				if granted, err := f.Authorize(f.t.Context(), sc.Admitting(), held.Chunk.Key, held.Reservation()); err != nil || !granted {
					f.t.Fatalf("grant: %t %v", granted, err)
				}
				if _, err := f.Settle(f.t.Context(), sc.Admitting(), held.Chunk.Key, held.Reservation(),
					session.Result{Payload: json.RawMessage(`{"words":[]}`), SpeechSeconds: speech, Paid: true}); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			f.t.Fatal(err)
		}
	}
}

var fullCover = session.AllowanceClaim{Funded: true}

const (
	monthlyReserved  = `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key LIKE 'monthly:%'`
	ownerSpeechTotal = `SELECT COALESCE(sum(speech_seconds),0) FROM owner_usage WHERE uid='owner'`
)

func TestCoveredReleaseReopensExpiredAudioOnce(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	admitRecording(t, f.Store, "neighbour", 1000, 40)
	f.expire("owner")
	f.expire("neighbour")
	f.exec(`UPDATE sessions SET empty_at=clock_timestamp() WHERE uid='owner' AND capture_start_s=1000`)
	want := PaidRelease{State: "processing", Chunks: 3, Seconds: 120, Reopened: 1}
	if got := f.release("payment", fullCover, true); got != want {
		t.Fatalf("dry run = %+v", got)
	}
	if held := f.one(`SELECT count(*) FROM session_chunks WHERE uid='owner' AND allowance_deadline IS NOT NULL`); held != 3 {
		t.Fatalf("a dry run released %v", 3-held)
	}
	if got := f.release("payment", fullCover, false); got != want {
		t.Fatalf("release = %+v", got)
	}
	leases, err := f.Claim(t.Context(), session.GPU, 5, 120, time.Minute)
	if err != nil || len(leases) != 1 || leases[0].Chunk.CaptureStart != 1000 || leases[0].Chunk.UID != "owner" || leases[0].Attempt != 1 {
		t.Fatalf("expired chunk was not claimable first: %+v %v", leases, err)
	}
	if closed := f.one(`SELECT count(*) FROM sessions WHERE uid='owner' AND empty_at IS NOT NULL`); closed != 0 {
		t.Fatalf("sessions still closed as empty = %v", closed)
	}
	if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "processing"}) {
		t.Fatalf("same key = %+v", got)
	}
	if got := f.release("later", fullCover, false); got != (PaidRelease{State: "none"}) {
		t.Fatalf("later key = %+v", got)
	}
	if untouched := f.one(`SELECT count(*) FROM session_chunks WHERE uid='neighbour' AND state='failed'`); untouched != 1 {
		t.Fatalf("neighbour = %v", untouched)
	}
}

// Calls that race, a webhook and the review say, release and charge the audio once.
func TestConcurrentCoveredReleasesChargeOnce(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expire("owner")
	var wait sync.WaitGroup
	results := make([]PaidRelease, 6)
	for i := range results {
		wait.Go(func() {
			key := []string{"payment", "payment", "review"}[i%3]
			var err error
			if results[i], err = f.ReleasePaid(context.WithoutCancel(t.Context()), "owner", key, &session.AllowanceClaim{Seconds: 500, Period: "2026-12"}, false); err != nil {
				t.Errorf("release: %v", err)
			}
		})
	}
	wait.Wait()
	var chunks int64
	for _, r := range results {
		chunks += r.Chunks
	}
	if reserved := f.one(monthlyReserved); chunks != 2 || reserved != 80 {
		t.Fatalf("released %d chunks and reserved %v seconds", chunks, reserved)
	}
	if n := f.transcribe(4); n != 2 {
		t.Fatalf("transcribed %d", n)
	}
	if speech, reserved := f.one(ownerSpeechTotal), f.one(monthlyReserved); speech != 8 || reserved != 8 {
		t.Fatalf("charged %v, still reserved %v", speech, reserved)
	}
}

func TestFiniteCoverReleasesOldestFirstWithinTheLimit(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{3000, 1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expire("owner")
	left := session.AllowanceClaim{Seconds: 90}
	if got := f.release("one", left, false); got != (PaidRelease{State: "processing", Chunks: 2, Seconds: 80, Reopened: 1, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
	if newest := f.one(`SELECT capture_start_s FROM session_chunks WHERE uid='owner' AND allowance_deadline IS NOT NULL`); newest != 3000 {
		t.Fatalf("still held = %v", newest)
	}
	// The edge's number does not include what Go reserved, so the same remainder comes back.
	if got := f.release("two", left, false); got != (PaidRelease{State: "capped", OverLimit: 1}) {
		t.Fatalf("second = %+v", got)
	}
	// A refused key records nothing, so a top-up under the same key is judged afresh.
	if got := f.release("two", session.AllowanceClaim{Seconds: 120}, false); got.Chunks != 1 || got.Seconds != 40 {
		t.Fatalf("after a top-up = %+v", got)
	}
	if got := f.release("spent", session.AllowanceClaim{}, false); got != (PaidRelease{State: "none"}) {
		t.Fatalf("nothing left = %+v", got)
	}
}

func TestCoveredReleaseIsBoundedPerCall(t *testing.T) {
	f := newCoverFixture(t)
	for i := range 6 {
		admitRecording(t, f.Store, "owner", float64(10000*(i+1)), 7000)
	}
	first := f.release("one", fullCover, false)
	if first.Chunks != 4 || first.OverLimit != 2 || first.Seconds > CoverReleaseSeconds {
		t.Fatalf("first = %+v", first)
	}
	if rest := f.release("two", fullCover, false); rest.Chunks != 2 || rest.OverLimit != 0 {
		t.Fatalf("rest = %+v", rest)
	}
}

func TestAudioStaysClosedBehindEveryFence(t *testing.T) {
	for name, c := range map[string]struct {
		fence string
		held  bool // the fence also keeps audio that is still held
	}{
		"audio deleted":         {fence: `UPDATE session_chunks SET object_uri=NULL,object_generation=NULL`},
		"audio cleanup due":     {fence: `UPDATE session_chunks SET staging_purge_at=clock_timestamp()`},
		"audio about to go":     {fence: `UPDATE session_chunks SET received_at=clock_timestamp()-interval '13 days 21 hours'`},
		"old copy reused":       {fence: `UPDATE session_chunks SET object_generation=(extract(epoch FROM clock_timestamp()-interval '14 days')*1000000)::bigint`},
		"conversation deleted":  {fence: `UPDATE sessions SET deleted_at=clock_timestamp()`, held: true},
		"deletion queued":       {fence: `INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions`, held: true},
		"account being deleted": {fence: `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')`, held: true},
		"owner refused":         {fence: `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),0,'',true,false)`, held: true},
		"privacy purge since":   {fence: `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),1,'',false,false)`},
		"retention hold":        {fence: `INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,true FROM sessions`, held: true},
		"handback may be done":  {fence: `INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',9)`},
		"failed early":          {fence: `UPDATE session_chunks SET settled_at=allowance_deadline-interval '1 second'`},
		"failed without a hold": {fence: `UPDATE session_chunks SET allowance_deadline=NULL`},
		"was sent":              {fence: `UPDATE session_chunks SET reserved_at=now(),reservation='1',authorized_at=now()`},
		"journal audio":         {fence: `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"journal_content":"x"}'`},
		"own key":               {fence: `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"funding":"byok"}'`, held: true},
	} {
		t.Run(name, func(t *testing.T) {
			for _, expired := range []bool{true, false} {
				if !expired && !c.held {
					continue
				}
				f := newCoverFixture(t)
				admitRecording(t, f.Store, "owner", 1000, 40)
				if expired {
					f.expire("owner")
				} else {
					f.exec(`UPDATE session_chunks SET allowance_deadline=statement_timestamp()+interval '1 hour'`)
				}
				if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
					t.Fatalf("expired %t: listed before the fence = %v", expired, owners)
				}
				f.exec(c.fence)
				if owners := f.due(); len(owners) != 0 {
					t.Fatalf("expired %t: listed = %v", expired, owners)
				}
				got, err := f.ReleasePaid(t.Context(), "owner", "review", &session.AllowanceClaim{Funded: true}, false)
				if name == "owner refused" {
					if !errors.Is(err, queue.ErrErased) { // the whole owner is refused before any audio is read
						t.Fatalf("expired %t: refused owner = %+v %v", expired, got, err)
					}
				} else if err != nil || got != (PaidRelease{State: "none"}) {
					t.Fatalf("expired %t: release = %+v %v", expired, got, err)
				}
				if moved := f.one(`SELECT count(*) FROM session_chunks WHERE state='pending' AND ready_at<'infinity'`); moved != 0 {
					t.Fatalf("expired %t: released %v", expired, moved)
				}
			}
		})
	}
}

func TestCoverDueListsOwnersAtRiskOldestAudioFirst(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "neighbour", 1000, 40)
	if owners := f.due(); len(owners) != 0 { // both are due in six days
		t.Fatalf("early = %v", owners)
	}
	const soon = `UPDATE session_chunks SET allowance_deadline=statement_timestamp()+interval '23 hours',received_at=received_at-$2::float8*interval '1 day' WHERE uid=$1`
	f.exec(soon, "owner", 5)
	if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
		t.Fatalf("due = %v", owners)
	}
	f.exec(soon, "neighbour", 6)
	if owners := f.due(); !slices.Equal(owners, []string{"neighbour", "owner"}) {
		t.Fatalf("order = %v", owners)
	}
}
