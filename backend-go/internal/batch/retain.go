package batch

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	ArtifactRetention = 24 * time.Hour
	ReceiptRetention  = 45 * 24 * time.Hour
	retentionPageSize = 64
)

// ReceiptRetentionStore prunes only terminal receipts past their own deadline.
// Held and unacknowledged receipts are excluded even when older than the cutoff.
type ReceiptRetentionStore interface {
	PruneReceipts(ctx context.Context, g queue.Guarded, owner Owner, cutoff time.Time, limit int) (int, error)
}

// Retention runs a bounded B24 page under a real queue guard. Each storage
// delete uses the immutable object generation from the inventory.
type Retention struct {
	Inventory ArtifactStore
	Objects   Objects
	Receipts  ReceiptRetentionStore
	Clock     Clock
}

// Work checkpoints a due page and yields if another page may be available.
func (s Retention) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	if s.Inventory == nil || s.Objects == nil || s.Receipts == nil || s.Clock == nil {
		return queue.Fail(CauseUnwired)
	}
	job, err := DecodeJob(r.Job())
	if err != nil || job.Kind != KindRetain {
		return queue.Fail(CauseInvalidJob)
	}
	owner := Owner{ID: job.OwnerID, Epoch: job.Epoch}
	more := false
	err = r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var err error
		more, err = s.retainPage(ctx, g, owner)
		return err
	})
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	if more {
		return queue.Yield(queue.CauseNone, 0)
	}
	return queue.Done()
}

// Exhausted leaves the retention job available for operator recovery.
func (Retention) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func (s Retention) retainPage(ctx context.Context, g queue.Guarded, owner Owner) (bool, error) {
	now, err := s.Clock.WorkerNow(ctx, g)
	if err != nil {
		return false, err
	}
	artifacts, err := s.Inventory.DueArtifacts(ctx, g, owner, retentionPageSize)
	if err != nil {
		return false, err
	}
	if err := checkRetentionPage(owner, now, artifacts); err != nil {
		return false, err
	}
	for _, artifact := range artifacts {
		if err := s.Objects.Delete(ctx, g, artifact); err != nil {
			return false, err
		}
	}
	if len(artifacts) != 0 {
		if err := s.Inventory.RecordDeleted(ctx, g, artifacts); err != nil {
			return false, err
		}
	}
	n, err := s.Receipts.PruneReceipts(ctx, g, owner, now.Add(-ReceiptRetention), retentionPageSize)
	return len(artifacts) == retentionPageSize || n == retentionPageSize, err
}

func checkRetentionPage(owner Owner, now time.Time, artifacts []Artifact) error {
	if len(artifacts) > retentionPageSize {
		return ErrEraseInventory
	}
	for _, a := range artifacts {
		if a.Key.OwnerID != owner.ID || a.Key.Epoch != owner.Epoch ||
			a.CleanupAfter.IsZero() || a.CleanupAfter.After(now) || a.Object.Generation < 1 {
			return ErrEraseInventory
		}
	}
	return nil
}
