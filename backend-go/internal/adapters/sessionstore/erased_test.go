package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The last paid try of a piece ends with its recording. It counts as one failed try, not as words and not as open.
func TestAFinalTryOfADeletedRecordingEndsOnce(t *testing.T) {
	words := session.Result{Payload: json.RawMessage(`{}`), SpeechSeconds: 1, Paid: true}
	for name, answer := range map[string]func(context.Context, lockBench, Lease) error{
		"while its reply is saved": func(ctx context.Context, b lockBench, held Lease) error {
			return b.RecordVendorReceipt(ctx, b.a, held.Chunk.Key, held.Reservation(), words)
		},
		"when it settles": func(ctx context.Context, b lockBench, held Lease) error {
			changed, err := b.Settle(ctx, b.a, held.Chunk.Key, held.Reservation(), words)
			if changed {
				err = errors.New("the answer of a deleted recording settled")
			}
			return err
		},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				ctx, ended := t.Context(), map[string]int{}
				b.observeFinal = func(outcome string, n int) { ended[outcome] += n }
				held := b.vendorHeld(0)
				if ok, err := b.Authorize(ctx, b.a, held.Chunk.Key, held.Reservation()); err != nil || !ok {
					t.Fatalf("authorize = %t, %v", ok, err)
				}
				if _, err := b.pool.Exec(ctx, `UPDATE sessions SET deleted_at=now();
					UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"vendor_resend":"second_error"}'`); err != nil {
					t.Fatal(err)
				}
				if err := answer(ctx, b, held); err != nil && !errors.Is(err, session.ErrDeleted) {
					t.Fatal(err)
				}
				var closed bool
				if err := b.pool.QueryRow(ctx, "SELECT state='failed' AND paid AND result IS NULL FROM session_chunks").Scan(&closed); err != nil || !closed {
					t.Fatalf("the piece is not closed: %v", err)
				}
				if len(ended) != 1 || ended["failed_again"] != 1 {
					t.Fatalf("outcomes = %v", ended)
				}
			})
		})
	}
}
