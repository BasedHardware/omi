package main

import (
	"context"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

type lostCompute struct {
	lease     batch.ComputeLease
	expiresAt time.Duration
}

// Advance only scripted replay rows in the private database. The production
// claim and recovery paths still decide from the lease token and database time.
func (k *kernel) advanceCompute(ctx context.Context) error {
	for _, sid := range slices.Sorted(maps.Keys(k.lost)) {
		pending := k.lost[sid]
		if k.Elapsed() < pending.expiresAt {
			continue
		}
		lease := pending.lease.Lease
		_, err := k.pool.Exec(ctx, `UPDATE queue_jobs SET lease_until=least(lease_until,clock_timestamp()),
			ready_at=least(ready_at,clock_timestamp())
			WHERE uid=$1 AND job_key=$2 AND lease_token=$3 AND state='leased'`,
			lease.Key.OwnerID, lease.JobKey, lease.Token)
		if err != nil {
			return err
		}
	}
	for _, key := range slices.Sorted(maps.Keys(k.retryDue)) {
		if k.Elapsed() < k.retryDue[key] {
			continue
		}
		_, err := k.pool.Exec(ctx, `UPDATE queue_jobs SET ready_at=least(ready_at,clock_timestamp())
			WHERE job_key=$1 AND state='ready'`, key)
		if err != nil {
			return err
		}
		delete(k.retryDue, key)
	}
	return nil
}

func (k *kernel) emitRetry(lease batch.ComputeLease, cause string) {
	k.Emit(lease.Unit.Key.OwnerID, "unit", lease.Unit.Key.SegmentID, "retry", "retry_scheduled",
		map[string]any{"cause": cause, "attempt": lease.Lease.Attempt, "held": false},
		map[string]any{"lease": lease.Lease.Token})
	k.TagDuration("retry_delay_s", rules.ComputeRetryDelay(lease.Lease.Attempt))
}
