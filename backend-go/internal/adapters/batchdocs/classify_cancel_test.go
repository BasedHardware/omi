package batchdocs

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestClassifyCancelIsNotStoreRetry(t *testing.T) {
	err := classify(context.Canceled)
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("cancel = %v", err)
	}
	if _, ok := errors.AsType[*docstore.CallError](err); ok {
		t.Fatal("bare cancel became CallError")
	}
	if queue.FromError(err, CauseStoreUnavailable) != queue.Abort() {
		t.Fatal("FromError did not abort a cancel")
	}
	unavailable := classify(&docstore.CallError{Kind: docstore.KindTransient, Code: "Unavailable"})
	classified, ok := errors.AsType[queue.Classified](unavailable)
	if !ok || classified.Outcome() != queue.Retry(CauseStoreUnavailable, 0) {
		t.Fatalf("unavailable = %v", unavailable)
	}
}

func TestStoreDeadlineRetriesUncertainWrite(t *testing.T) {
	if got := queue.FromError(classify(context.DeadlineExceeded), CauseStoreRejected); got != queue.Retry(CauseStoreUnavailable, 0) {
		t.Fatalf("deadline outcome = %v", got)
	}
}
