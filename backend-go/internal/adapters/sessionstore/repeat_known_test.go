package sessionstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// C went alone earlier and was skipped as silent, failed for good, or finished as a phone retry that may never be
// published. Beside a covered B it would keep that result, so the upload is refused and goes whole.
func TestTrimmedUploadIsRefusedWhenItsNewPieceIsAlreadyKnown(t *testing.T) {
	t.Parallel()
	for state, change := range map[string]string{
		"silent":  ``,
		"failed":  `state='failed'`,
		"blocked": `state='complete',settled_at=clock_timestamp(),metadata=metadata||'{"phone_retry":true,"phone_retry_blocked":true}'::jsonb`,
	} {
		t.Run(state, func(t *testing.T) {
			t.Parallel()
			f := newRepeatFixture(t)
			whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
			tail := repeatChunk(t, repeatOwner, 1120, 1180, "C", nil)
			alone := tail
			if state == "silent" {
				alone.State, alone.Route, alone.Object = session.Silent, "", session.ObjectRef{}
			}
			for name, c := range map[string]session.Chunk{"A+B": whole, "C": alone} {
				if _, err := f.admit(repeatContent(name), []session.Chunk{c}); err != nil {
					t.Fatal(err)
				}
			}
			f.settle(whole.Key)
			if change != "" {
				if _, err := f.s.pool.Exec(t.Context(), `UPDATE session_chunks SET `+change+` WHERE chunk_key=$1`, tail.Key); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}, whole.Key); !errors.Is(err, session.ErrCoveredChanged) {
				t.Fatalf("a %s piece was reused: %v", state, err)
			}
			if f.receipt("B+C") != nil {
				t.Fatal("a refused upload left a receipt")
			}
			unit := repeatChunk(t, repeatOwner, 1060, 1180, "B+C", nil)
			if _, err := f.admit(repeatContent("B+C"), []session.Chunk{unit}); err != nil {
				t.Fatal(err)
			}
			if n := f.count(`SELECT count(*) FROM session_chunks WHERE state='pending'`); n != 1 {
				t.Fatalf("%d chunks pending; B+C must be transcribed whole", n)
			}
		})
	}
}
