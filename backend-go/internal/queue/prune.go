// Package queue: PruneCompleted deletes terminal completed queue_jobs rows older than a
// retention cutoff (default 30d in prod-jobs Postgres). Only internal queue bookkeeping rows
// with state='completed' and a non-null outcome are eligible; active, leased, waiting, blocked,
// parked, tenant, and erasure-barrier rows are never touched.
package queue

import (
	"context"
	"fmt"
	"time"
)

// DefaultRetention is the default retention window for completed internal queue_jobs rows.
const DefaultRetention = 30 * 24 * time.Hour

// MinRetention guards against accidental near-zero retention windows.
const MinRetention = 7 * 24 * time.Hour

// PruneCompleted deletes up to limit completed queue_jobs rows whose updated_at is strictly
// before olderThan. It enforces MinRetention against s.clock.Now() and never touches
// non-terminal jobs, parked jobs, queue_tenants, or queue_erasure tombstones.
func (s *Store) PruneCompleted(ctx context.Context, olderThan time.Time, limit int) (int64, error) {
	if olderThan.IsZero() {
		return 0, fmt.Errorf("prune completed queue_jobs: cutoff time must be non-zero")
	}
	maxCutoff := s.clock.Now().UTC().Add(-MinRetention)
	if olderThan.UTC().After(maxCutoff) {
		return 0, fmt.Errorf(
			"prune completed queue_jobs: cutoff %s is newer than minimum retention floor %s",
			olderThan.UTC().Format(time.RFC3339),
			maxCutoff.Format(time.RFC3339),
		)
	}
	if limit <= 0 {
		return 0, fmt.Errorf("prune completed queue_jobs: limit must be positive, got %d", limit)
	}
	tag, err := s.pool.Exec(ctx, `
DELETE FROM queue_jobs
WHERE job_key IN (
    SELECT job_key
    FROM queue_jobs
    WHERE state = 'completed'
      AND outcome IS NOT NULL
      AND updated_at < $1
    ORDER BY updated_at ASC, job_key ASC
    LIMIT $2
)`, olderThan.UTC(), limit)
	if err != nil {
		return 0, fmt.Errorf("prune completed queue_jobs: %w", err)
	}
	return tag.RowsAffected(), nil
}
