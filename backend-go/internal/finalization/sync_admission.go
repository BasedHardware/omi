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
			plan, err := s.Folded.PlanFoldedSync(ctx, scope.Admitting(), ref)
			intent = plan.Intent
			if err != nil || intent == (Intent{}) {
				return err
			}
			if intent.Ref != ref || !intent.FoldedSync() {
				return ErrInvalid
			}
			if req.PendingOwnerEpoch > 0 && intent.OwnerEpoch-1 != req.PendingOwnerEpoch {
				return ErrStale
			}
			if !plan.Bound && req.ExpectedSourceRevision > 0 && intent.SourceRevision != req.ExpectedSourceRevision {
				return ErrSourceChanged
			}
			return s.scheduleFoldedSync(ctx, scope, plan)
		})
	})
	if err != nil {
		return Intent{}, err
	}
	return intent, nil
}

// The caller holds the subject lock through queue reservation and Firestore binding.
func (s *Service) scheduleFoldedSync(ctx context.Context, scope *queue.Scope, plan FoldedSyncPlan) error {
	intent := plan.Intent
	job, err := enqueueIntent(ctx, scope, intent)
	if err != nil {
		return err
	}
	if job.Outcome != nil {
		if plan.Bound && *job.Outcome == queue.TerminalSuccess {
			return nil
		}
		return queue.ErrState
	}
	// The plan verified a live binding. An already active job can reuse
	// it without another Firestore transaction.
	if !plan.Bound || job.Initializing {
		if err := s.Folded.BindFoldedSync(ctx, scope.Admitting(), plan); err != nil {
			return err
		}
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
