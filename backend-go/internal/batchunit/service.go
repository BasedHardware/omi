package batchunit

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Admitter is what admission needs from the queue.
type Admitter interface {
	Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error
}

// Service admits units and handles their jobs. Every dependency is a field: nothing is
// reached through a global.
type Service struct {
	Queue    Admitter
	Speech   Speech
	Results  Results
	Accounts Accounts
	Observer Observer
	Keys     Keys
}

// Entitlement reads the owner-wide funding fact for notifications and safety checks.
func (s *Service) Entitlement(ctx context.Context, a queue.Admitting, owner string) (queue.EntitlementSnapshot, error) {
	funding, err := s.Accounts.Admissible(ctx, a, owner)
	if err != nil {
		return queue.EntitlementSnapshot{}, err
	}
	return funding.entitlement(false)
}

// Admit enqueues a unit for an owner. Admitting the same unit again returns the first job.
func (s *Service) Admit(ctx context.Context, owner string, unit Unit) (queue.Job, error) {
	if err := unit.Validate(); err != nil {
		return queue.Job{}, err
	}
	var admitted queue.Job
	err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		funding, admitErr := s.Accounts.Admissible(ctx, sc.Admitting(), owner)
		if admitErr != nil {
			return fmt.Errorf("admit unit: %w", admitErr)
		}
		unit.BYOK = unit.BYOK || funding.OwnKey
		dispatchFunding := sc.DispatchFundingEnabled() && unit.Route == Provider && !unit.BYOK && !unit.AlreadyPaid
		job, err := newJob(s.Keys(owner, unit.ID), owner, unit, dispatchFunding)
		if err != nil {
			return err
		}
		fact, err := funding.entitlement(job.FundingExempt)
		if err != nil {
			return err
		}
		if fact.Generation > 0 {
			if observeErr := sc.ObserveEntitlement(ctx, fact); observeErr != nil {
				return observeErr
			}
		}
		enqueued, inserted, enqueueErr := sc.Enqueue(ctx, job)
		if enqueueErr != nil {
			return fmt.Errorf("admit unit: %w", enqueueErr)
		}
		admitted = enqueued
		s.Observer.Admitted(!inserted)
		return nil
	})
	return admitted, err
}

// Work transcribes the unit and stores the result, unless a receipt shows that is done.
func (s *Service) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	defer r.Observe(StepSpeech)()
	job := r.Job()
	if receipt, ok := Stored(job.Checkpoint); ok {
		if receipt.Operation != queue.OperationID(job.Key, StepSpeech) {
			return queue.Fail(CauseInputUnreadable)
		}
		s.Observer.Transcribed(true)
		return queue.Done()
	}
	input, err := processingInput(job.Meta)
	if err != nil {
		return queue.Fail(CauseInputUnreadable)
	}
	var receipt Receipt
	err = r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		req := request(g, job, input)
		transcript, runErr := s.transcribe(ctx, r, g, input, req)
		if runErr != nil {
			return runErr
		}
		receipt, runErr = s.Results.Put(ctx, g, req, transcript)
		return runErr
	})
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	s.Observer.Transcribed(false)
	return s.finish(receipt)
}

func (s *Service) transcribe(ctx context.Context, r *queue.Run, g queue.Guarded, input routedInput, req Request) (Transcript, error) {
	fact, err := s.dispatchFunding(ctx, g, input, req.Owner)
	if err != nil {
		return Transcript{}, err
	}
	providerPaid := input.Route == Provider && !input.BYOK && !input.AlreadyPaid
	if !providerPaid {
		if fundingErr := r.AuthorizeTimedFunding(ctx, fact); fundingErr != nil {
			return Transcript{}, fundingErr
		}
	}
	if input.AlreadyPaid {
		return s.Speech.Recover(ctx, g, req)
	}
	dispatch, err := s.Speech.Prepare(ctx, g, req)
	if err != nil {
		return Transcript{}, err
	}
	if providerPaid {
		fact, err = s.dispatchFunding(ctx, g, input, req.Owner)
		if err != nil {
			return Transcript{}, err
		}
		if err := r.BeginPaidDispatch(ctx, g, fact); err != nil {
			return Transcript{}, err
		}
	}
	return dispatch(ctx, g)
}

func (s *Service) dispatchFunding(ctx context.Context, g queue.Guarded, input routedInput, owner string) (queue.EntitlementSnapshot, error) {
	funding, err := s.Accounts.Runnable(ctx, g, owner)
	if err != nil {
		return queue.EntitlementSnapshot{}, err
	}
	exempt := input.BYOK || input.AlreadyPaid
	fact, err := funding.entitlement(exempt)
	if err != nil {
		return queue.EntitlementSnapshot{}, err
	}
	if fact.Exhausted && input.Route == Provider && !exempt {
		var deadline time.Time
		if input.FundingDeadline != nil {
			deadline = *input.FundingDeadline
		}
		return fact, queue.DenyDispatch(fact, deadline)
	}
	return fact, nil
}

// finish records the receipt and completes the job in one fenced write.
func (*Service) finish(receipt Receipt) queue.Outcome {
	checkpoint, err := Checkpoint(receipt)
	if err != nil {
		return queue.Fail(CauseStepFailed)
	}
	return queue.DoneAt(StepStored, checkpoint)
}

// Exhausted settles a job whose attempts ran out. The last attempt may have died after the
// vendor charged and before the receipt was saved, so it asks the vendor what it committed.
// A committed result is stored and the job succeeds; it is never paid for twice and never
// thrown away. With nothing committed, the job parks with the cause that exhausted it.
func (s *Service) Exhausted(ctx context.Context, r *queue.Reconcile) queue.Resolution {
	return s.Reconcile(ctx, r, func(err error) queue.Resolution {
		return queue.LaterOnError(err, CauseStepFailed)
	})
}

// Reconcile settles exhausted work and lets the caller classify step errors.
// Queue handlers that use the standard retry policy call Exhausted.
func (s *Service) Reconcile(ctx context.Context, r *queue.Reconcile, onError func(error) queue.Resolution) queue.Resolution {
	job := r.Job()
	if receipt, ok := Stored(job.Checkpoint); ok {
		if receipt.Operation != queue.OperationID(job.Key, StepSpeech) {
			return queue.Park()
		}
		s.Observer.Transcribed(true)
		return queue.Resolved()
	}
	input, err := processingInput(job.Meta)
	if err != nil {
		return queue.Park()
	}
	var receipt Receipt
	err = r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		req := request(g, job, input)
		transcript, callErr := s.Speech.Recover(ctx, g, req)
		if callErr != nil {
			return callErr
		}
		receipt, callErr = s.Results.Put(ctx, g, req, transcript)
		return callErr
	})
	if errors.Is(err, ErrNotCommitted) {
		return queue.Park()
	}
	if err != nil {
		return onError(err)
	}
	checkpoint, err := Checkpoint(receipt)
	if err != nil {
		return onError(err)
	}
	if err := r.Save(ctx, StepStored, checkpoint); err != nil {
		return onError(err)
	}
	s.Observer.Transcribed(true)
	return queue.Resolved()
}

func request(g queue.Guarded, job queue.Job, input routedInput) Request {
	return Request{CaptureAt: job.CaptureAt, LateCapture: job.LateCapture, Operation: g.Operation(StepSpeech), Owner: job.Tenant, UnitID: job.Subject, Route: input.Route, BYOK: input.BYOK, Source: Source(input.stored)}
}
