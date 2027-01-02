package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestCoveredReplacementUsesOnlyItsNewReservation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name  string
		claim session.AllowanceClaim
		want  float64
	}{
		{"metered", *metered(60), 12},
		{"funded", fullCover, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newCoverFixture(t)
			admitClaimed(t, f.Store, "owner", 1000, 60, metered(60))
			leases, claimErr := f.Claim(t.Context(), session.GPU, 1, 120, time.Minute)
			if claimErr != nil || len(leases) != 1 {
				t.Fatalf("claim: %d leases, %v", len(leases), claimErr)
			}
			held := leases[0]
			if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				closed, err := f.CloseCopyGone(t.Context(), sc.Admitting(), held)
				if err != nil || !closed {
					t.Fatalf("close: %t %v", closed, err)
				}
				old := held.Chunk.Object
				fresh := session.ObjectRef{URI: old.URI, Generation: old.Generation + 1}
				return f.Replaced(t.Context(), sc.Admitting(), held.Chunk.Key, old, fresh)
			}); err != nil {
				t.Fatal(err)
			}
			if got := reservedSeconds(t, f.Store, "owner", grantKey+claimMonth); got != 0 {
				t.Fatalf("initial refund left %v", got)
			}
			if got := f.release("cover", tc.claim, false); got.Reopened != 1 {
				t.Fatalf("release: %+v", got)
			}
			if n := f.transcribe(12); n != 1 {
				t.Fatalf("transcribed %d chunks", n)
			}
			if got := reservedSeconds(t, f.Store, "owner", grantKey+claimMonth); got != tc.want {
				t.Errorf("reserved %v, want %v", got, tc.want)
			}
			_, _, charged, err := f.OwnerSpeech(t.Context(), "owner")
			if err != nil || charged[claimMonth] != tc.want {
				t.Errorf("metered %v, want %v: %v", charged, tc.want, err)
			}
		})
	}
}
