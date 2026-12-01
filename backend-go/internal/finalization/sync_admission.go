package finalization

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (s *Service) admitFoldedSync(ctx context.Context, req AdmissionRequest) (Intent, error) {
	ref := req.Ref
	var intent Intent
	err := s.Queue.Tenant(ctx, ref.Owner, func(scope *queue.Scope) error {
		return scope.Subject(ctx, Kind, ref.ID, func() error {
			var bound bool
			var err error
			intent, bound, err = s.Folded.PlanFoldedSync(ctx, scope.Admitting(), ref)
			if err != nil || intent == (Intent{}) {
				return err
			}
			if intent.Ref != ref || !intent.FoldedSync() {
				return ErrInvalid
			}
			if req.PendingOwnerEpoch > 0 && intent.OwnerEpoch-1 != req.PendingOwnerEpoch {
				return ErrStale
			}
			if !bound && req.ExpectedSourceRevision > 0 && intent.SourceRevision != req.ExpectedSourceRevision {
				return ErrSourceChanged
			}
			return s.scheduleFoldedSync(ctx, scope, intent, bound)
		})
	})
	if err != nil {
		return Intent{}, err
	}
	return intent, nil
}

// The caller holds the subject lock through queue reservation and Firestore binding.
func (s *Service) scheduleFoldedSync(ctx context.Context, scope *queue.Scope, intent Intent, bound bool) error {
	job, err := enqueueIntent(ctx, scope, intent)
	if err != nil {
		return err
	}
	if job.Outcome != nil {
		if bound && *job.Outcome == queue.TerminalSuccess {
			return nil
		}
		return queue.ErrState
	}
	if bound && !job.Initializing {
		// The fenced plan already verified the binding and the queue no
		// longer needs activation. A replay only returns the existing intent.
		return nil
	}
	if err := s.Folded.BindFoldedSync(ctx, scope.Admitting(), intent); err != nil {
		return err
	}
	return scope.Activate(ctx, intent.JobID)
}

func (s *Service) expireFoldedSync(ctx context.Context, run *queue.Reconcile, intent Intent) (bool, error) {
	var expired bool
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var err error
		expired, err = s.Folded.ExpireFoldedSync(ctx, g, intent)
		return err
	})
	return expired, err
}
