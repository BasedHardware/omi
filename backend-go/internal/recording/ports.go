package recording

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Outbox commits the deduplication receipt and the recording in one transaction.
type Outbox interface {
	ApplyRecordingFact(context.Context, queue.Admitting, SpanID, Fact) error
}
