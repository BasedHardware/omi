package finalization

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ReplayStore owns durable sync-revision waits and validated operator redrive.
type ReplayStore interface {
	DeferSyncRevision(ctx context.Context, g queue.Guarded, claim Claim, expected int64) (time.Duration, error)
	PrepareRedrive(ctx context.Context, a queue.Admitting, intent Intent, previousEpoch int64, grants int) error
}

// ErrSourceChanged identifies a failed content compare-and-apply. The replay
// store independently checks whether the durable sync revision advanced.
var ErrSourceChanged = errors.New("finalization: source changed during processing")

func (s *Service) persistError(ctx context.Context, run *queue.Run, claim Claim, revision int64, err error) error {
	if !errors.Is(err, ErrSourceChanged) {
		return err
	}
	delay, replayErr := s.deferSyncRevision(ctx, run, claim, revision)
	if replayErr != nil {
		return replayErr
	}
	return queue.Classify(err, queue.Yield(CauseChanged, delay))
}

func (s *Service) deferSyncRevision(ctx context.Context, run *queue.Run, claim Claim, revision int64) (time.Duration, error) {
	var delay time.Duration
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var storeErr error
		delay, storeErr = s.Replay.DeferSyncRevision(ctx, g, claim, revision)
		return storeErr
	})
	return delay, err
}

// Redrive reopens the exact parked managed job. If SQL redrive fails after the
// Firestore transaction, repeating this operation completes the pending handoff.
func (s *Service) Redrive(ctx context.Context, intent Intent, expectedEpoch int64) error {
	if !intent.valid() || intent.RequiresBYOK || expectedEpoch <= 0 {
		return ErrInvalid
	}
	return s.redrive(ctx, intent.Ref, intent.JobID, expectedEpoch, func(stored Intent) bool { return stored == intent })
}

// RedriveFoldedSync retries a parked Go job at the requested owner and queue
// epochs. It preserves both the Firestore receipt map and SQL checkpoint.
func (s *Service) RedriveFoldedSync(ctx context.Context, ref Ref, revision, ownerEpoch, queueEpoch int64) error {
	if ref.Owner == "" || ref.ID == "" || revision <= 0 || ownerEpoch <= 0 || queueEpoch <= 0 {
		return ErrInvalid
	}
	return s.redrive(ctx, ref, JobID(ref, revision), queueEpoch, func(stored Intent) bool {
		return stored.Ref == ref && stored.Revision == revision && stored.OwnerEpoch == ownerEpoch
	})
}

func (s *Service) redrive(ctx context.Context, ref Ref, key string, expectedEpoch int64, matches func(Intent) bool) error {
	if s.Replay == nil {
		return ErrInvalid
	}
	return s.Queue.Tenant(ctx, ref.Owner, func(scope *queue.Scope) error {
		return scope.Subject(ctx, Kind, ref.ID, func() error {
			job, err := scope.Get(ctx, key)
			if err != nil {
				return err
			}
			existing, err := readIntent(job)
			if err != nil || job.Kind != Kind || !matches(existing) || job.State != queue.StateParked ||
				job.Outcome == nil || *job.Outcome != queue.TerminalFailure || job.Token != expectedEpoch {
				return queue.ErrState
			}
			if prepareErr := s.Replay.PrepareRedrive(ctx, scope.Admitting(), existing, expectedEpoch, job.BudgetRequeues); prepareErr != nil {
				return prepareErr
			}
			return scope.Redrive(ctx, key, expectedEpoch)
		})
	})
}
