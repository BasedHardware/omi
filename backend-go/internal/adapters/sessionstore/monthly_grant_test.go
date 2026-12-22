package sessionstore

import (
	"crypto/sha256"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var grantNow = time.Date(2026, 12, 15, 12, 0, 0, 0, time.UTC)

// admitGranted admits one pending chunk of the given length under the edge's grant.
func admitGranted(t *testing.T, s *Store, uid string, start, duration float64, grant *session.FreeGrant) {
	t.Helper()
	if err := tryAdmitGranted(t, s, uid, start, duration, grant); err != nil {
		t.Fatal(err)
	}
}

func tryAdmitGranted(t *testing.T, s *Store, uid string, start, duration float64, grant *session.FreeGrant) error {
	t.Helper()
	return s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		key := session.Key(uid, start, sha256.Sum256([]byte("clip")))
		_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), key.UploadID(), []session.Chunk{{
			UID: uid, Key: key, CaptureStart: start, CaptureEnd: start + duration,
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1},
		}}, session.UploadDetails{Files: 1, Lane: "fresh", FreeGrant: grant})
		return err
	})
}

// chunkSeconds sums chunk seconds of one owner that are held (parked) or claimable.
func chunkSeconds(t *testing.T, s *Store, uid string, held bool) float64 {
	t.Helper()
	var total float64
	err := s.pool.QueryRow(t.Context(), `SELECT COALESCE(sum(capture_end_s-capture_start_s),0) FROM session_chunks
 WHERE uid=$1 AND (ready_at='infinity')=$2`, uid, held).Scan(&total)
	if err != nil {
		t.Fatal(err)
	}
	return total
}

func reservedSeconds(t *testing.T, s *Store, uid, key string) float64 {
	t.Helper()
	var total float64
	err := s.pool.QueryRow(t.Context(), `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations
 WHERE uid=$1 AND request_key=$2`, uid, key).Scan(&total)
	if err != nil {
		t.Fatal(err)
	}
	return total
}

func TestMonthlyGrantAdmitsFreeAudioOnlyWithinTheGrant(t *testing.T) {
	s, h := audioStore(t, grantNow)
	grant := &session.FreeGrant{Seconds: 600, Period: "2026-12"}
	// Without a grant a free owner's audio is held, as before.
	admitGranted(t, s, "existing", 10, 100, nil)
	if got := chunkSeconds(t, s, "existing", true); got != 100 {
		t.Fatalf("ungranted audio held = %v, want 100", got)
	}
	admitGranted(t, s, "existing", 1000, 300, grant)
	admitGranted(t, s, "existing", 2000, 300, grant)
	admitGranted(t, s, "existing", 3000, 300, grant)
	if got := chunkSeconds(t, s, "existing", false); got != 600 {
		t.Fatalf("granted audio claimable = %v, want 600", got)
	}
	if got := chunkSeconds(t, s, "existing", true); got != 400 {
		t.Fatalf("held = %v, want 400 (100 ungranted + 300 over the grant)", got)
	}
	// A second request holding the same stale grant cannot spend it again.
	admitGranted(t, s, "existing", 4000, 300, grant)
	if got := chunkSeconds(t, s, "existing", false); got != 600 {
		t.Fatalf("a stale grant admitted more: claimable = %v, want 600", got)
	}
	if got := reservedSeconds(t, s, "existing", "monthly:2026-12"); got != 600 {
		t.Fatalf("reserved = %v, want 600", got)
	}
	// The grant spends the owner's monthly pool: on demand shows it as used.
	if v := audioRequest(t, h, "existing", "", 200); v.SecondsUsed != 600 {
		t.Fatalf("seconds used = %d, want 600", v.SecondsUsed)
	}
}

func TestMonthlyGrantHoldsUnderConcurrentUploads(t *testing.T) {
	s, _ := audioStore(t, grantNow)
	grant := &session.FreeGrant{Seconds: 600, Period: "2026-12"}
	var g sync.WaitGroup
	for i := range 12 {
		g.Go(func() {
			if err := tryAdmitGranted(t, s, "existing", float64(1000*(i+1)), 200, grant); err != nil {
				t.Error(err)
			}
		})
	}
	g.Wait()
	if got := chunkSeconds(t, s, "existing", false); got != 600 {
		t.Fatalf("concurrent uploads admitted %v seconds against a 600 second grant", got)
	}
	if got := reservedSeconds(t, s, "existing", "monthly:2026-12"); got != 600 {
		t.Fatalf("reserved = %v, want 600", got)
	}
}

// Python used 200 of the 300 free minutes, so the edge says 100 minutes (6000 s) remain.
// Go's own 100 minutes never reach that number: the next upload gets nothing.
func TestMonthlyGrantCountsEverythingGoAdmittedAgainstTheEdgeRemainder(t *testing.T) {
	s, _ := audioStore(t, grantNow)
	grant := &session.FreeGrant{Seconds: 6000, Period: "2026-12"}
	admitGranted(t, s, "existing", 1000, 6000, grant)
	admitGranted(t, s, "existing", 20000, 60, grant)
	if got := chunkSeconds(t, s, "existing", false); got != 6000 {
		t.Fatalf("claimable = %v, want 6000", got)
	}
	if got := chunkSeconds(t, s, "existing", true); got != 60 {
		t.Fatalf("held = %v, want 60", got)
	}
	// A smaller remainder later in the month (Python spent more) shrinks it further.
	admitGranted(t, s, "existing", 30000, 60, &session.FreeGrant{Seconds: 100, Period: "2026-12"})
	if got := chunkSeconds(t, s, "existing", false); got != 6000 {
		t.Fatalf("claimable = %v, want 6000", got)
	}
}

func TestMonthlyGrantReplayDoesNotChargeTwice(t *testing.T) {
	s, _ := audioStore(t, grantNow)
	grant := &session.FreeGrant{Seconds: 600, Period: "2026-12"}
	for range 3 {
		admitGranted(t, s, "existing", 1000, 300, grant)
	}
	if got := reservedSeconds(t, s, "existing", "monthly:2026-12"); got != 300 {
		t.Fatalf("replays reserved %v, want 300", got)
	}
	admitGranted(t, s, "existing", 2000, 300, grant)
	if got := chunkSeconds(t, s, "existing", false); got != 600 {
		t.Fatalf("claimable = %v, want 600: a replay spent grant", got)
	}
}

func TestMonthlyGrantNeedsTheCurrentPeriodAndAFreeOwner(t *testing.T) {
	s, _ := audioStore(t, grantNow)
	admitGranted(t, s, "existing", 1000, 100, &session.FreeGrant{Seconds: 600, Period: "2026-11"})
	admitGranted(t, s, "existing", 2000, 100, &session.FreeGrant{Seconds: 0, Period: "2026-12"})
	admitGranted(t, s, "existing", 3000, 100, &session.FreeGrant{Seconds: -5, Period: "2026-12"})
	if got := chunkSeconds(t, s, "existing", false); got != 0 {
		t.Fatalf("a grant for another period or no seconds admitted %v", got)
	}
	// A paid owner is unaffected: nothing parks and nothing is reserved against the grant.
	admitGranted(t, s, "paid", 1000, 100, &session.FreeGrant{Seconds: 600, Period: "2026-12"})
	if got := chunkSeconds(t, s, "paid", true); got != 0 {
		t.Fatalf("paid owner held %v", got)
	}
	if got := reservedSeconds(t, s, "paid", "monthly:2026-12"); got != 0 {
		t.Fatalf("paid owner reserved %v against a grant", got)
	}
	// The introductory grant keeps its own, once-per-account accounting.
	admitGranted(t, s, "new", 1000, 100, &session.FreeGrant{Seconds: 50, Period: "2026-12"})
	if got := chunkSeconds(t, s, "new", false); got != 100 {
		t.Fatalf("new owner claimable = %v, want 100", got)
	}
	if got := reservedSeconds(t, s, "new", "monthly:2026-12"); got != 0 {
		t.Fatalf("introductory owner charged the monthly grant: %v", got)
	}
}

func TestMonthlyGrantRenewsWithTheMonthAndIsBoundedByTheMonthlyPool(t *testing.T) {
	s, _ := audioStore(t, grantNow)
	// A grant above the monthly allowance is clamped to it.
	for i := range 3 {
		admitGranted(t, s, "existing", float64(1000+10000*i), 6000, &session.FreeGrant{Seconds: 99999, Period: "2026-12"})
	}
	admitGranted(t, s, "existing", 30000, 10, &session.FreeGrant{Seconds: 99999, Period: "2026-12"})
	if got := chunkSeconds(t, s, "existing", false); got != 18000 {
		t.Fatalf("claimable = %v, want 18000", got)
	}
	s.Plans.Clock = clock.Fixed{T: grantNow.AddDate(0, 1, 0)}
	admitGranted(t, s, "existing", 40000, 500, &session.FreeGrant{Seconds: 600, Period: "2027-01"})
	if got := reservedSeconds(t, s, "existing", "monthly:2027-01"); got != 500 {
		t.Fatalf("new month reserved %v, want 500", got)
	}
}
