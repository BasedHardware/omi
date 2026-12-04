package finalization

import (
	"context"
	"errors"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// HandbackCompletedSync transfers a completed folded job back to Python. An
// active, failed or parked job needs separate recovery of any paid operation.
func (s *Service) HandbackCompletedSync(ctx context.Context, ref Ref, revision, epoch int64) error {
	if s.Handback == nil || ref.Owner == "" || ref.ID == "" || revision <= 0 || epoch <= 0 || epoch == math.MaxInt64 {
		return ErrInvalid
	}
	return s.Queue.Tenant(ctx, ref.Owner, func(scope *queue.Scope) error {
		return scope.Subject(ctx, Kind, ref.ID, func() error {
			job, err := scope.Get(ctx, JobID(ref, revision))
			if errors.Is(err, queue.ErrAbsent) {
				return ErrStale
			}
			if err != nil {
				return err
			}
			intent, err := readIntent(job)
			if err != nil || job.Kind != Kind || intent.Ref != ref || intent.Revision != revision || intent.OwnerEpoch != epoch {
				return ErrStale
			}
			if job.State != queue.StateCompleted || job.Outcome == nil || *job.Outcome != queue.TerminalSuccess {
				return queue.ErrState
			}
			return s.Handback.HandbackFoldedSync(ctx, scope.Admitting(), intent)
		})
	})
}
