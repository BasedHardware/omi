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
			var err error
			intent, err = s.bindFoldedSync(ctx, scope, req)
			return err
		})
	})
	if err != nil {
		return Intent{}, err
	}
	return intent, nil
}

func (s *Service) bindFoldedSync(ctx context.Context, scope *queue.Scope, req AdmissionRequest) (Intent, error) {
	intent, bound, err := s.Folded.PlanFoldedSync(ctx, scope.Admitting(), req.Ref)
	if err != nil || intent == (Intent{}) {
		return intent, err
	}
	if intent.Ref != req.Ref || !intent.FoldedSync() {
		return Intent{}, ErrInvalid
	}
	if req.PendingOwnerEpoch > 0 && intent.OwnerEpoch-1 != req.PendingOwnerEpoch {
		return Intent{}, ErrStale
	}
	if !bound && req.ExpectedSourceRevision > 0 && intent.SourceRevision != req.ExpectedSourceRevision {
		return Intent{}, ErrSourceChanged
	}
	job, err := enqueueIntent(ctx, scope, intent)
	if err != nil {
		return Intent{}, err
	}
	if job.Outcome != nil {
		if bound && *job.Outcome == queue.TerminalSuccess {
			return intent, nil
		}
		return Intent{}, queue.ErrState
	}
	if err := s.Folded.BindFoldedSync(ctx, scope.Admitting(), intent); err != nil {
		return Intent{}, err
	}
	return intent, scope.Activate(ctx, intent.JobID)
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
