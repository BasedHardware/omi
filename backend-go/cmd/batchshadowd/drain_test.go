package main

import (
	"context"
	"errors"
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
func startHeld(ctx, held context.Context, t *testing.T, grace time.Duration) (*queuetest.Harness, string, heldHandler, <-chan error) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), shadowKinds()...)
	key := enqueueWorkerTestJob(t, h)
	handler := heldHandler{entered: make(chan struct{}), release: make(chan struct{})}
	ended := make(chan error, 1)
	go func() {
		ended <- runWorkers(ctx, held, h.Store, map[string]queue.Handler{batchunit.Kind: handler}, grace, func() { <-ctx.Done() })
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
	h, key, handler, ended := startHeld(ctx, t.Context(), t, time.Minute)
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
	ctx, signal := context.WithCancel(t.Context())
	defer signal()
	h, key, _, ended := startHeld(ctx, t.Context(), t, 50*time.Millisecond)
	signal()
	requireCutOff(t, h, key, ended)
}

// The signal cancels the tasks' context before, or well before, the lost leadership is
// known, so that context's cause never names the loss. The handler still gets no grace.
func TestLostLeadershipEndsTheGraceAfterASignal(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name  string
		pause time.Duration
	}{{"together", 0}, {"during the drain", 100 * time.Millisecond}} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ctx, signal := context.WithCancel(t.Context())
			defer signal()
			held, lost := context.WithCancel(t.Context())
			defer lost()
			h, key, _, ended := startHeld(ctx, held, t, time.Hour)
			if tc.pause == 0 {
				lost() // the watcher has seen the loss, but the signal wins the tasks' context
			}
			signal()
			if cause := context.Cause(ctx); !errors.Is(cause, context.Canceled) || errors.Is(cause, errLeadershipLost) {
				t.Fatalf("cause = %v, want the signal's cancellation", cause)
			}
			if tc.pause > 0 {
				select {
				case err := <-ended:
					t.Fatalf("the drain ended before the loss: %v", err)
				case <-time.After(tc.pause):
				}
				lost()
			}
			requireCutOff(t, h, key, ended)
		})
	}
}

// requireCutOff waits for the drain to cancel the handler and return its lease.
func requireCutOff(t *testing.T, h *queuetest.Harness, key string, ended <-chan error) {
	t.Helper()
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
}
