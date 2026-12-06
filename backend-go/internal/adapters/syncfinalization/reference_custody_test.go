package syncfinalization

import (
	"context"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestUnsupportedRowFences(t *testing.T) {
	t.Parallel()
	err := referenceConflict(&httpx.Fault{Kind: httpx.FaultStatus, Status: http.StatusConflict, Code: "unsupported_row"})
	assertFence(t, err)
	if !errors.Is(err, finalization.ErrInvalid) {
		t.Fatal("unsupported_row dropped ErrInvalid")
	}
	var guard queue.Guarded
	for _, call := range []func() error{
		func() error {
			return OrdinaryCustody{}.Reserve(context.Background(), guard, finalization.Claim{}, finalization.Conversation{})
		},
		func() error {
			return OrdinaryCustody{}.CompleteCapture(context.Background(), guard, finalization.Claim{}, finalization.Conversation{})
		},
		func() error {
			return OrdinaryCustody{}.DeleteEmpty(context.Background(), guard, finalization.Claim{}, finalization.Conversation{})
		},
	} {
		assertFence(t, call())
	}
}

func TestUnsettledReferenceStillYields(t *testing.T) {
	t.Parallel()
	err := referenceConflict(&httpx.Fault{Kind: httpx.FaultStatus, Status: http.StatusConflict, Code: "operation_unsettled"})
	classified, ok := errors.AsType[queue.Classified](err)
	if !ok || classified.Outcome() != queue.Yield(finalization.CauseStore, time.Minute) {
		t.Fatalf("unsettled = %v", err)
	}
	if classified.Outcome() == queue.Fence(finalization.CauseInvalid) {
		t.Fatal("unsettled was fenced")
	}
}

func assertFence(t *testing.T, err error) {
	t.Helper()
	classified, ok := errors.AsType[queue.Classified](err)
	if !ok || classified.Outcome() != queue.Fence(finalization.CauseInvalid) {
		t.Fatalf("got %v, want fence", err)
	}
	if classified.Outcome() == queue.Yield(finalization.CauseStore, time.Minute) ||
		classified.Outcome() == queue.Yield(finalization.CauseArchiveOpen, time.Minute) {
		t.Fatal("still yielding")
	}
}
