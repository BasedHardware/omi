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
			var terminal bool
			err := scope.WithEnqueue(ctx, func(admitting queue.Admitting, enqueue func(queue.NewJob) (queue.Job, error)) error {
				var admitErr error
				intent, admitErr = s.Folded.AdmitFoldedSync(ctx, admitting, req, func(in Intent, bound bool) error {
					var reserveErr error
					terminal, reserveErr = reserveFoldedSync(enqueue, req, in, bound)
					return reserveErr
				})
				return admitErr
			})
			if err != nil || intent == (Intent{}) || terminal {
				return err
			}
			return scope.Activate(ctx, intent.JobID)
		})
	})
	if err != nil {
		return Intent{}, err
	}
	return intent, nil
}

func reserveFoldedSync(enqueue func(queue.NewJob) (queue.Job, error), req AdmissionRequest, in Intent, bound bool) (bool, error) {
	if in.Ref != req.Ref || !in.FoldedSync() {
		return false, ErrInvalid
	}
	if req.PendingOwnerEpoch > 0 && in.OwnerEpoch-1 != req.PendingOwnerEpoch {
		return false, ErrStale
	}
	if !bound && req.ExpectedSourceRevision > 0 && in.SourceRevision != req.ExpectedSourceRevision {
		return false, ErrSourceChanged
	}
	newJob, err := in.newJob()
	if err != nil {
		return false, err
	}
	job, err := enqueue(newJob)
	if err != nil {
		return false, err
	}
	if !matchesEnqueuedIntent(job, in) {
		return false, ErrInvalid
	}
	if job.Outcome != nil && (!bound || *job.Outcome != queue.TerminalSuccess) {
		return false, queue.ErrState
	}
	return job.Outcome != nil, nil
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
