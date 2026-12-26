package listen

import (
	"context"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

type cancelOnSend struct {
	Socket
	cancel context.CancelFunc
	writes int
}

func (s *cancelOnSend) Send(Session, Message) error {
	s.writes++
	s.cancel()
	return nil
}

func TestDrainDuringWriteStopsBeforeNextReadyMessage(t *testing.T) {
	t.Parallel()
	// Repeat the tie between a ready reader and cancellation. A single select
	// chooses randomly when both are ready.
	for range 64 {
		ctx, cancel := context.WithCancel(t.Context())
		upstream := &cancelOnSend{cancel: cancel}
		p := pump{upstream: upstream}
		ready := make(chan incoming, 2)
		ready <- incoming{}
		ready <- incoming{}
		event := p.run(ctx, clock.System{}, ready, nil)
		cancel()
		if event.Cause != rules.CauseDrain || upstream.writes != 1 {
			t.Fatalf("cause=%v writes=%d, want drain after first write", event.Cause, upstream.writes)
		}
	}
}

func TestRestartAckDeadline(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		start := time.Now()
		in := make(chan incoming)
		done := make(chan struct{})
		go func() {
			defer close(done)
			waitRestartAck(t.Context(), clock.System{}, in)
		}()
		synctest.Wait()
		time.Sleep(time.Second)
		in <- incoming{} // in-flight audio does not extend the deadline
		<-done
		if elapsed := time.Since(start); elapsed != 2*time.Second {
			t.Fatalf("restart wait = %v", elapsed)
		}
	})
}
