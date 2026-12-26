package finalization

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// historicalRecorder keeps every event fanout hands to delivery; the fake answers as usual.
type historicalRecorder struct {
	*fakePorts
	events []IntegrationEvent
}

func (r *historicalRecorder) Deliver(ctx context.Context, g queue.Guarded, event IntegrationEvent, targets []Target, budget DeliveryBudget) (bool, error) {
	r.mu.Lock()
	r.events = append(r.events, event)
	r.mu.Unlock()
	return r.fakePorts.Deliver(ctx, g, event, targets, budget)
}

// The historical tier read from the conversation reaches delivery, which keeps such a conversation's exports quiet.
func TestFanoutPassesTheHistoricalTierToDelivery(t *testing.T) {
	t.Parallel()
	for _, historical := range []bool{false, true} {
		t.Run(map[bool]string{false: "ordinary", true: "historical"}[historical], func(t *testing.T) {
			t.Parallel()
			p, req := fixture()
			p.conversation.Historical = historical
			recorder := &historicalRecorder{fakePorts: p}
			s, h := setup(t, p, queuetest.Policy())
			s.Integrations = recorder
			intent := admit(t, s, req)
			h.Start(map[string]queue.Handler{Kind: s})
			settled(t, h, intent, queue.TerminalSuccess)
			p.mu.Lock()
			defer p.mu.Unlock()
			if len(recorder.events) == 0 {
				t.Fatal("fanout delivered nothing")
			}
			for _, event := range recorder.events {
				if event.Historical != historical {
					t.Fatalf("event historical %v, conversation %v", event.Historical, historical)
				}
			}
		})
	}
}
