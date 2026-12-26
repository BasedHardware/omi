package sessionstore

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (b lockBench) handOverSilence(ctx context.Context, held Lease) error {
	changed, err := b.HandoverGPU(ctx, b.a, held.Chunk.Key, held.Reservation(), 3, true, nil)
	if err == nil && !changed {
		return errors.New("nothing settled")
	}
	return err
}

// A Finish waits until every chunk of its recording has a revision. A GPU failure without speech settles
// the chunk for good, so it must leave one too, or the recording never finishes.
func TestAHandoverWithoutSpeechAdvancesOnlyARecording(t *testing.T) {
	for name, tc := range map[string]struct {
		admit    func(lockBench) error
		revision int
	}{
		"a recording": {func(b lockBench) error { return b.recording(b.t.Context(), 100) }, 1},
		"a file":      {func(b lockBench) error { return b.upload(b.t.Context(), session.ExternalUpload, 100) }, 0},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				if err := tc.admit(b); err != nil {
					t.Fatal(err)
				}
				held := b.grant()
				if err := b.handOverSilence(t.Context(), held); err != nil {
					t.Fatal(err)
				}
				var revision, chunk int
				var dirty, publishable, paid bool
				if err := b.pool.QueryRow(t.Context(), `SELECT s.revision,COALESCE(c.result_revision,0),s.dirty_since IS NOT NULL,`+publishableRecord+`,c.paid
					FROM sessions s JOIN session_chunks c USING(uid,session_id)`).Scan(&revision, &chunk, &dirty, &publishable, &paid); err != nil {
					t.Fatal(err)
				}
				advanced := tc.revision == 1
				if revision != tc.revision || chunk != tc.revision || dirty != advanced || publishable != advanced || paid {
					t.Fatalf("session at %d, chunk at %d, dirty %t, publishable %t, paid %t", revision, chunk, dirty, publishable, paid)
				}
				if changed, err := b.HandoverGPU(t.Context(), b.a, held.Chunk.Key, held.Reservation(), 3, true, nil); err != nil || changed {
					t.Fatalf("a repeated report changed the chunk: %t, %v", changed, err)
				}
			})
		})
	}
}

func TestAHandoverWithoutSpeechAndAnUploadTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		if err := b.recording(t.Context(), 100); err != nil {
			t.Fatal(err)
		}
		held := b.grant()
		uploaded, settled := b.race(held.Chunk.SessionID, func(ctx context.Context) error {
			return b.recording(ctx, 100, 102)
		}, func(ctx context.Context) error { return b.handOverSilence(ctx, held) })
		if uploaded != nil || settled != nil {
			t.Fatalf("upload: %v; handover: %v", uploaded, settled)
		}
	})
}
