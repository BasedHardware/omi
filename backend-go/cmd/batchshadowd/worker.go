package main

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type cohortHandler struct {
	units  *batchunit.Service
	cohort []string
	budget *readBudget
}

func (h cohortHandler) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	if !slices.Contains(h.cohort, run.Job().Tenant) {
		return queue.Fence(causeOutsideCohort)
	}
	if err := h.budget.available(ctx); err != nil {
		return queue.FromError(classifyBudgetStop(err), batchunit.CauseStepFailed)
	}
	return h.units.Work(ctx, run)
}

func (h cohortHandler) Exhausted(ctx context.Context, run *queue.Reconcile) queue.Resolution {
	if !slices.Contains(h.cohort, run.Job().Tenant) {
		return queue.Fenced(causeOutsideCohort)
	}
	if err := h.budget.available(ctx); err != nil {
		return reconcileReadError(err)
	}
	return h.units.Reconcile(ctx, run, reconcileReadError)
}

func reconcileReadError(err error) queue.Resolution {
	if stop, ok := errors.AsType[*budgetStopError](err); ok {
		return queue.Later(causeBudgetStopped, stop.delay)
	}
	return queue.LaterOnError(err, batchunit.CauseStepFailed)
}

// The Python adapter classifies read failures as ordinary retries. A reservation can
// lose a race with another worker after the initial preflight, so preserve a budget
// stop as a yield that refunds the work attempt.
type budgetSpeech struct{ batchunit.Speech }

func (s budgetSpeech) Prepare(ctx context.Context, g queue.Guarded, req batchunit.Request) (batchunit.PreparedSpeech, error) {
	dispatch, err := s.Speech.Prepare(ctx, g, req)
	if err != nil {
		return nil, classifyBudgetStop(err)
	}
	return func(ctx context.Context, active queue.Guarded) (batchunit.Transcript, error) {
		result, callErr := dispatch(ctx, active)
		return result, classifyBudgetStop(callErr)
	}, nil
}

func (s budgetSpeech) Recover(ctx context.Context, g queue.Guarded, req batchunit.Request) (batchunit.Transcript, error) {
	result, err := s.Speech.Recover(ctx, g, req)
	return result, classifyBudgetStop(err)
}

type budgetAccounts struct{ batchunit.Accounts }

func (a budgetAccounts) Runnable(ctx context.Context, g queue.Guarded, owner string) (batchunit.AccountFunding, error) {
	funding, err := a.Accounts.Runnable(ctx, g, owner)
	return funding, classifyBudgetStop(err)
}

func classifyBudgetStop(err error) error {
	if stop, ok := errors.AsType[*budgetStopError](err); ok {
		return queue.Classify(err, queue.Yield(causeBudgetStopped, stop.delay))
	}
	return err
}
