package recording

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Deliver is only for immutable Firestore facts. SQL publications own their revision.
func Deliver(ctx context.Context, store Outbox, a queue.Admitting, span SpanID, fact Fact) error {
	if err := a.Err(); err != nil {
		return err
	}
	if span == "" || fact.ID == "" || !fact.State.Valid() || fact.At.IsZero() {
		return errors.New("invalid recording observation")
	}
	return store.ApplyRecordingFact(ctx, a, span, fact)
}
