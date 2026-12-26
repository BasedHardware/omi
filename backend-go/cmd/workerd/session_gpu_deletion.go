package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// All reads of one report end well inside batchComputeTimeout.
const (
	gpuResultReads = 3
	gpuResultPause = 300 * time.Millisecond
)

// refuseDeleted keeps a deleted card's words out of the store and out of usage.
// The audio never left our own GPU, so only a proven deletion closes the chunk.
// A partial or unclear cut settles, and publication handles it. The worker does
// not repeat a refused report, so a read that fails fast is tried again while it
// waits. A read that hangs is not: each report holds a queue connection, which
// heartbeats and admission need. Without an answer the attempt is given back and
// the chunk is transcribed again later.
func (s sessionGPU) refuseDeleted(ctx context.Context, a queue.Admitting, held sessionstore.Lease, ref session.ObjectRef) (bool, error) {
	var err error
	var deleted bool
	for tries := 1; ; tries++ {
		began := time.Now()
		err = s.store.CheckVendorSend(ctx, a, held.Chunk.Key, sessionstore.BeforeGPUResult)
		deleted = errors.Is(err, session.ErrDeleted)
		if err == nil || !deleted && sessionstore.UnsettledDeletion(err) {
			return false, nil
		}
		if deleted || tries == gpuResultReads || time.Since(began) > gpuResultPause || !pause(ctx, gpuResultPause) {
			break
		}
	}
	// The report's own time may be up. An attempt that is not given back counts
	// toward the cap that hands the chunk to a paid vendor.
	write, cancel := pg.Cleanup(ctx, 2*time.Second)
	defer cancel()
	err = s.store.RefuseVendor(write, a, held, err, sessionstore.BeforeGPUResult)
	if err == nil && deleted {
		s.reportCleanup(s.releaseStaged(write, a, held.Chunk))
	}
	s.reportCleanup(s.objects.DeleteResult(write, a, held.Chunk.Key, ref))
	return true, err
}

func pause(ctx context.Context, d time.Duration) bool {
	select {
	case <-time.After(d):
		return true
	case <-ctx.Done():
		return false
	}
}
