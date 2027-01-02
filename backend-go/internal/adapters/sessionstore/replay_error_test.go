package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestReplayPastBrokenReceipt(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		for _, at := range []float64{100, 200} {
			c := addComputeChunk(t, s, a, at, session.Modulate)
			held, err := s.Claim(ctx, session.Modulate, 1, 10, time.Minute)
			if err != nil || len(held) != 1 {
				t.Fatalf("claim: %v", err)
			}
			token := held[0].Reservation()
			if ok, err := s.Authorize(ctx, a, c.Key, token); !ok || err != nil {
				t.Fatalf("grant: %v", err)
			}
			r := session.Result{Paid: true, Payload: []byte(`{"words":[]}`), SpeechSeconds: 1}
			if err := s.RecordVendorReceipt(ctx, a, c.Key, token, r); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks
		SET lease_until=now()-interval '1 second' WHERE capture_start_s=100;
		ALTER TABLE session_chunks ADD CONSTRAINT reject_first
		CHECK (capture_start_s <> 100 OR state <> 'complete')`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ReplayVendorReceipt(ctx, session.Modulate); err == nil {
		t.Fatal("expected first settlement to fail")
	}
	if ok, err := s.ReplayVendorReceipt(ctx, session.Modulate); !ok || err != nil {
		t.Fatalf("healthy receipt blocked: %v", err)
	}
	if ok, err := s.ReplayVendorReceipt(ctx, ""); ok || err != nil {
		t.Fatalf("expiry sweep retried a deferred reply: %v", err)
	}
	if _, err := s.pool.Exec(ctx, `ALTER TABLE session_chunks DROP CONSTRAINT reject_first;
		UPDATE session_chunks SET ready_at=now() WHERE capture_start_s=100`); err != nil {
		t.Fatal(err)
	}
	if ok, err := s.ReplayVendorReceipt(ctx, ""); !ok || err != nil {
		t.Fatalf("repaired receipt: %v", err)
	}
}
