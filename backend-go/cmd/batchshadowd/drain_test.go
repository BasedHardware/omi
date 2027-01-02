package main

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// heldHandler works until released. Cancellation makes it write nothing.
type heldHandler struct {
	cohortHandler
	entered chan struct{}
	release chan struct{}
}

func (h heldHandler) Work(ctx context.Context, _ *queue.Run) queue.Outcome {
	close(h.entered)
	select {
	case <-ctx.Done():
		return queue.Abort()
	case <-h.release:
		return queue.Done()
	}
}

// startHeld runs workers under ctx until their one job is being worked on.
func startHeld(ctx context.Context, t *testing.T, grace time.Duration) (*queuetest.Harness, string, heldHandler, <-chan error) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), shadowKinds()...)
	key := enqueueWorkerTestJob(t, h)
	handler := heldHandler{entered: make(chan struct{}), release: make(chan struct{})}
	ended := make(chan error, 1)
	go func() {
		ended <- runWorkers(ctx, h.Store, map[string]queue.Handler{batchunit.Kind: handler}, grace, func() { <-ctx.Done() })
	}()
	select {
	case <-handler.entered:
	case err := <-ended:
		t.Fatalf("workers ended early: %v", err)
	case <-time.After(10 * time.Second):
		t.Fatal("the job was not claimed")
	}
	return h, key, handler, ended
}

func TestShutdownLetsARunningHandlerFinish(t *testing.T) {
	t.Parallel()
	ctx, signal := context.WithCancel(t.Context())
	defer signal()
	h, key, handler, ended := startHeld(ctx, t, time.Minute)
	signal()
	select {
	case err := <-ended:
		t.Fatalf("shutdown did not wait for the handler: %v", err)
	case <-time.After(100 * time.Millisecond):
	}
	close(handler.release)
	if err := <-ended; err != nil {
		t.Fatal(err)
	}
	job, err := h.Store.Get(t.Context(), key)
	if err != nil || job.Outcome == nil || *job.Outcome != queue.TerminalSuccess {
		t.Fatalf("interrupted job = %+v, %v", job, err)
	}
}

func TestShutdownReturnsTheLeaseOfAHandlerItCancels(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name  string
		cause error
		grace time.Duration
	}{
		{"grace spent", nil, 50 * time.Millisecond},
		{"leadership lost", errLeadershipLost, time.Hour},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ctx, stop := context.WithCancelCause(t.Context())
			defer stop(nil)
			h, key, _, ended := startHeld(ctx, t, tc.grace)
			stop(tc.cause)
			select {
			case err := <-ended:
				if err == nil {
					t.Fatal("a cut-off drain reported success")
				}
			case <-time.After(10 * time.Second):
				t.Fatal("the drain outlived its grace")
			}
			job, err := h.Store.Get(t.Context(), key)
			if err != nil || job.State != queue.StateReady || job.Attempts != 0 {
				t.Fatalf("the lease was not returned: %+v, %v", job, err)
			}
		})
	}
}
