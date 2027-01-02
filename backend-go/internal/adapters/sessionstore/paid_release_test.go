package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestReleasePaidPacesOnlyAPaidOwnerOnce(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 17, 15, 0, 0, 0, time.UTC)
	s, _ := testStore(t)
	b := docstoretest.Open(t)
	owner := b.Raw.Doc("users/owner")
	if _, err := owner.Set(t.Context(), map[string]any{}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/neighbour").Set(t.Context(), map[string]any{}); err != nil {
		t.Fatal(err)
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: now}}
	// A free owner without the new-free grant parks every chunk. Admitted out of capture order.
	admitRecording(t, s, "owner", 3000, 60)
	admitRecording(t, s, "owner", 1000, 40)
	admitRecording(t, s, "owner", 2000, 20)
	admitRecording(t, s, "neighbour", 1500, 30)
	parked := func(uid string) (n int) {
		t.Helper()
		if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM session_chunks
 WHERE uid=$1 AND ready_at='infinity' AND allowance_deadline IS NOT NULL`, uid).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	receipts := func() (n int) {
		t.Helper()
		if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM session_audio_reservations WHERE uid='owner'`).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	if parked("owner") != 3 || parked("neighbour") != 1 {
		t.Fatalf("setup parked owner=%d neighbour=%d", parked("owner"), parked("neighbour"))
	}

	// Still free: nothing moves and nothing is recorded, so the free allowance is not spent.
	if got, err := s.ReleasePaid(t.Context(), "owner", "paid-release:checkout", nil, false); err != nil || got != (PaidRelease{State: "unpaid"}) {
		t.Fatalf("free owner = %+v %v", got, err)
	}
	if parked("owner") != 3 || receipts() != 0 {
		t.Fatalf("free owner released %d or recorded %d", 3-parked("owner"), receipts())
	}
	// An owner workerd has never seen is unpaid too.
	if got, err := s.ReleasePaid(t.Context(), "stranger", "paid-release:checkout", nil, false); err != nil || got.State != "unpaid" {
		t.Fatalf("stranger = %+v %v", got, err)
	}

	// The owner pays (a trial counts: Firestore stores a paid plan with a future period end).
	end := now.Add(7 * 24 * time.Hour).Unix()
	if _, err := owner.Set(t.Context(), map[string]any{"subscription": map[string]any{
		"plan": "unlimited_v2", "status": "active", "current_period_end": end,
	}}); err != nil {
		t.Fatal(err)
	}
	// A dry run answers what the release would do and writes nothing.
	dry, err := s.ReleasePaid(t.Context(), "owner", "paid-release:backfill:owner", nil, true)
	if err != nil || dry != (PaidRelease{State: "processing", Chunks: 3, Seconds: 120}) {
		t.Fatalf("dry run = %+v %v", dry, err)
	}
	if parked("owner") != 3 || receipts() != 0 {
		t.Fatalf("dry run released %d or recorded %d", 3-parked("owner"), receipts())
	}
	got, err := s.ReleasePaid(t.Context(), "owner", "paid-release:checkout", nil, false)
	if err != nil || got != (PaidRelease{State: "processing", Chunks: 3, Seconds: 120}) {
		t.Fatalf("paid release = %+v %v", got, err)
	}
	if parked("owner") != 0 || parked("neighbour") != 1 {
		t.Fatalf("after release parked owner=%d neighbour=%d", parked("owner"), parked("neighbour"))
	}
	// Oldest first, PaidReleaseRate seconds of audio per second: 0, 40/4 and (40+20)/4 seconds.
	rows, err := s.pool.Query(t.Context(), `SELECT capture_start_s,
 EXTRACT(EPOCH FROM ready_at-min(ready_at) OVER ())::float8,(metadata->>'paid_until')::bigint
 FROM session_chunks WHERE uid='owner' ORDER BY capture_start_s`)
	if err != nil {
		t.Fatal(err)
	}
	var offsets []float64
	for rows.Next() {
		var start, offset float64
		var paidUntil int64
		if scanErr := rows.Scan(&start, &offset, &paidUntil); scanErr != nil {
			t.Fatal(scanErr)
		}
		if paidUntil != end {
			t.Fatalf("chunk %v paid_until = %d", start, paidUntil)
		}
		offsets = append(offsets, offset)
	}
	if rows.Err() != nil || len(offsets) != 3 || offsets[0] != 0 || offsets[1] != 10 || offsets[2] != 15 {
		t.Fatalf("pace offsets = %v %v", offsets, rows.Err())
	}
	// Only the oldest chunk is claimable now; the paced ones wait for their turn.
	leases, err := s.Claim(t.Context(), session.GPU, 5, 120, time.Minute)
	if err != nil || len(leases) != 1 || leases[0].Chunk.CaptureStart != 1000 || leases[0].Chunk.UID != "owner" {
		t.Fatalf("claim = %+v %v", leases, err)
	}

	// A retried call returns its first state and releases nothing; a later webhook finds nothing held.
	if got, err := s.ReleasePaid(t.Context(), "owner", "paid-release:checkout", nil, false); err != nil || got != (PaidRelease{State: "processing"}) {
		t.Fatalf("retry = %+v %v", got, err)
	}
	if got, err := s.ReleasePaid(t.Context(), "owner", "paid-release:subscription", nil, false); err != nil || got != (PaidRelease{State: "none"}) {
		t.Fatalf("second webhook = %+v %v", got, err)
	}
	if receipts() != 2 {
		t.Fatalf("receipts = %d", receipts())
	}
	// A paid owner's new upload is not parked, so there is nothing for a release to find.
	admitRecording(t, s, "owner", 4000, 10)
	if parked("owner") != 0 {
		t.Fatal("paid upload parked")
	}
}
