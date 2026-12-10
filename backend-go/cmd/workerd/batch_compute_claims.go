package main

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// queueComputeClaims adapts the queue's duration-filtered external lease
// (PQ1b) to the compute plane's claim port.
type queueComputeClaims struct{ store *queue.Store }

func (c queueComputeClaims) LeaseExternalWithin(ctx context.Context, kinds []string, limit int, maxSeconds float64) ([]queue.Leased, error) {
	return c.store.LeaseExternalWithOptions(ctx, kinds, limit, queue.ExternalLeaseOptions{MaxAudioSeconds: maxSeconds})
}

var _ batchComputeClaims = queueComputeClaims{}
