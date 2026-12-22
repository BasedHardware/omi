package sessionstore

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func coverStore(t *testing.T) (*Store, func(query string, args ...any)) {
	t.Helper()
	s, _ := testStore(t)
	b := docstoretest.Open(t)
	for _, uid := range []string{"owner", "neighbour"} {
		if _, err := b.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: time.Date(2026, 12, 22, 15, 0, 0, 0, time.UTC)}}
	return s, func(query string, args ...any) {
		t.Helper()
		if _, err := s.pool.Exec(context.Background(), query, args...); err != nil {
			t.Fatal(err)
		}
	}
}

func coverRelease(t *testing.T, s *Store, key string, claim session.AllowanceClaim, dryRun bool) PaidRelease {
	t.Helper()
	claim.Period = "2026-12"
	got, err := s.ReleasePaid(t.Context(), "owner", key, &claim, dryRun)
	if err != nil {
		t.Fatal(err)
	}
	return got
}

const expireHeld = `UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 hour' WHERE state='pending' AND uid=$1 AND capture_start_s=$2`

func TestCoveredReleaseReopensExpiredAudioOnce(t *testing.T) {
	s, exec := coverStore(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, s, "owner", start, 40)
	}
	admitRecording(t, s, "neighbour", 1000, 40)
	exec(expireHeld, "owner", 1000)
	exec(expireHeld, "neighbour", 1000)
	// Any claim on the route settles overdue holds as failed.
	if _, err := s.Claim(t.Context(), session.GPU, 1, 120, time.Minute); err != nil {
		t.Fatal(err)
	}
	exec(`UPDATE sessions SET empty_at=clock_timestamp() WHERE uid='owner' AND capture_start_s=1000`)
	funded := session.AllowanceClaim{Funded: true}
	want := PaidRelease{State: "processing", Chunks: 3, Seconds: 120, Held: 2, Reopened: 1}
	if got := coverRelease(t, s, "review", funded, true); got != want {
		t.Fatalf("dry run = %+v", got)
	}
	if got := coverRelease(t, s, "review", funded, false); got != want {
		t.Fatalf("release = %+v", got)
	}
	var marked int
	if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM session_chunks WHERE metadata @> '{"cover_release": true}' AND uid='owner'`).Scan(&marked); err != nil || marked != 3 {
		t.Fatalf("marked chunks = %d %v", marked, err)
	}
	leases, err := s.Claim(t.Context(), session.GPU, 5, 120, time.Minute)
	if err != nil || len(leases) != 1 || leases[0].Chunk.CaptureStart != 1000 || leases[0].Chunk.UID != "owner" || leases[0].Attempt != 1 {
		t.Fatalf("expired chunk was not claimable first: %+v %v", leases, err)
	}
	var closed int
	if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM sessions WHERE uid='owner' AND empty_at IS NOT NULL`).Scan(&closed); err != nil || closed != 0 {
		t.Fatalf("discarded sessions = %d %v", closed, err)
	}
	if got := coverRelease(t, s, "review", funded, false); got != (PaidRelease{State: "processing"}) {
		t.Fatalf("same key = %+v", got)
	}
	if got := coverRelease(t, s, "later", funded, false); got != (PaidRelease{State: "none"}) {
		t.Fatalf("later key = %+v", got)
	}
	var untouched int
	if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM session_chunks WHERE uid='neighbour' AND state='failed'`).Scan(&untouched); err != nil || untouched != 1 {
		t.Fatalf("neighbour = %d %v", untouched, err)
	}
}

func TestFiniteCoverReleasesOldestFirstAndChargesOnce(t *testing.T) {
	s, _ := coverStore(t)
	for _, start := range []float64{3000, 1000, 2000} {
		admitRecording(t, s, "owner", start, 40)
	}
	left := session.AllowanceClaim{Seconds: 90}
	if got := coverRelease(t, s, "one", left, false); got != (PaidRelease{State: "processing", Chunks: 2, Seconds: 80, Held: 2, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
	var newest float64
	if err := s.pool.QueryRow(t.Context(), `SELECT capture_start_s FROM session_chunks WHERE uid='owner' AND allowance_deadline IS NOT NULL`).Scan(&newest); err != nil || newest != 3000 {
		t.Fatalf("still held = %v %v", newest, err)
	}
	// The edge does not see Go usage yet, so the same remainder comes back; the receipt keeps the 80 s charged.
	if got := coverRelease(t, s, "two", left, false); got != (PaidRelease{State: "capped", OverLimit: 1}) {
		t.Fatalf("second = %+v", got)
	}
	if got := coverRelease(t, s, "three", session.AllowanceClaim{Seconds: 120}, false); got.Chunks != 1 || got.Seconds != 40 {
		t.Fatalf("after a top-up = %+v", got)
	}
}

func TestExpiredAudioStaysClosedBehindEveryFence(t *testing.T) {
	for name, c := range map[string]struct {
		fence string
		want  PaidRelease
	}{
		"audio deleted":        {`UPDATE session_chunks SET object_uri=NULL,object_generation=NULL WHERE uid='owner'`, PaidRelease{State: "none", NoAudio: 1}},
		"audio purge due":      {`UPDATE session_chunks SET staging_purge_at=clock_timestamp() WHERE uid='owner'`, PaidRelease{State: "none", NoAudio: 1}},
		"audio too old":        {`UPDATE session_chunks SET received_at=clock_timestamp()-interval '14 days' WHERE uid='owner'`, PaidRelease{State: "none", NoAudio: 1}},
		"conversation gone":    {`UPDATE sessions SET deleted_at=clock_timestamp() WHERE uid='owner'`, PaidRelease{State: "none"}},
		"handback may be done": {`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',9)`, PaidRelease{State: "none", Blocked: 1}},
		"retention hold":       {`INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,true FROM sessions WHERE uid='owner'`, PaidRelease{State: "none", Blocked: 1}},
		"was sent":             {`UPDATE session_chunks SET reserved_at=now(),reservation='1',authorized_at=now() WHERE uid='owner'`, PaidRelease{State: "none"}},
		"journal audio":        {`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"journal_content":"x"}' WHERE uid='owner'`, PaidRelease{State: "none", Blocked: 1}},
	} {
		t.Run(name, func(t *testing.T) {
			s, exec := coverStore(t)
			admitRecording(t, s, "owner", 1000, 40)
			exec(expireHeld, "owner", 1000)
			if _, err := s.Claim(t.Context(), session.GPU, 1, 120, time.Minute); err != nil {
				t.Fatal(err)
			}
			exec(c.fence)
			if got := coverRelease(t, s, "review", session.AllowanceClaim{Funded: true}, false); got != c.want {
				t.Fatalf("release = %+v, want %+v", got, c.want)
			}
			if owners, err := s.CoverCandidates(t.Context(), "", 10); err != nil || len(owners) != 0 {
				t.Fatalf("candidates = %+v %v", owners, err)
			}
		})
	}
}

func TestCoverCandidatesListsOnlyDueOrExpiredOwners(t *testing.T) {
	s, exec := coverStore(t)
	admitRecording(t, s, "owner", 1000, 40)
	admitRecording(t, s, "neighbour", 1000, 40) // due in six days
	if owners, err := s.CoverCandidates(t.Context(), "", 10); err != nil || len(owners) != 0 {
		t.Fatalf("early = %+v %v", owners, err)
	}
	exec(`UPDATE session_chunks SET allowance_deadline=statement_timestamp()+interval '23 hours' WHERE uid='owner'`)
	owners, err := s.CoverCandidates(t.Context(), "", 10)
	if err != nil || len(owners) != 1 || owners[0] != (CoverCandidate{UID: "owner", Held: 1, Seconds: 40}) {
		t.Fatalf("due = %+v %v", owners, err)
	}
	if owners, err = s.CoverCandidates(t.Context(), "owner", 10); err != nil || len(owners) != 0 {
		t.Fatalf("next page = %+v %v", owners, err)
	}
}
