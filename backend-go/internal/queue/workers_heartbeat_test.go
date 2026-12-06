package queue

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

// Tests in this file cover the heartbeat that keeps a claim alive: the pool that renews
// every worker's lease, and a renewal that fails in transport without cancelling the lease.

func TestHeartbeatPoolCoversEveryWorker(t *testing.T) {
	t.Parallel()
	// jobd defaults to 8. workerd allows 64. A cap of 4 cannot renew either
	// set inside one Lease/3 when a renew waits on lock_timeout.
	for _, workers := range []int{1, 4, 8, 64} {
		if got := int(heartbeatMaxConns(workers)); got < workers {
			t.Fatalf("workers=%d heartbeat conns=%d, want one per worker", workers, got)
		}
	}
}

func TestRenewTransportErrorDoesNotCancelLiveLease(t *testing.T) {
	t.Parallel()
	ctx, s := workerStore(t)
	var injected atomic.Bool
	s.renewHook = func(context.Context, lease) error {
		if injected.CompareAndSwap(false, true) {
			return errors.New("statement timeout")
		}
		return nil
	}
	started := make(chan context.Context, 1)
	release := make(chan struct{})
	_, seen := run(t, ctx, s, funcHandler{work: func(work context.Context, _ *Run) Outcome {
		started <- work
		select {
		case <-release:
			return Done()
		case <-work.Done():
			return Abort()
		}
	}})
	enqueue(t, ctx, s, demo("job", "tenant"))
	var work context.Context
	select {
	case work = <-started:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	// First renew is at Lease/3. Wait past that and the short retry.
	select {
	case <-work.Done():
		t.Fatal("transport error cancelled a live lease")
	case <-time.After(s.cfg.Lease):
	}
	if !injected.Load() {
		t.Fatal("renew hook did not run")
	}
	job, err := s.Get(ctx, "job")
	if err != nil || job.State != StateLeased || job.Attempts != 1 {
		t.Fatalf("attempts moved after a transport error: %+v %v", job, err)
	}
	close(release)
	eventually(t, ctx, "handler finishes on the same lease", finished(t, ctx, s, "job"))
	job, err = s.Get(ctx, "job")
	if err != nil || job.Attempts != 1 || job.Outcome == nil || *job.Outcome != TerminalSuccess {
		t.Fatalf("after blip: %+v %v reports %v", job, err, seen.all())
	}
	if len(seen.all()) == 0 {
		t.Fatal("transport error was not reported")
	}
}
