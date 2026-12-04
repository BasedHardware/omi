package main

import (
	"context"
	"errors"
	"slices"
	"time"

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
		return queue.Yield(causeBudgetStopped, readRetry(err))
	}
	return h.units.Work(ctx, run)
}

func (h cohortHandler) Exhausted(ctx context.Context, run *queue.Reconcile) queue.Resolution {
	if !slices.Contains(h.cohort, run.Job().Tenant) {
		return queue.Fenced(causeOutsideCohort)
	}
	if err := h.budget.available(ctx); err != nil {
		return queue.Later(causeBudgetStopped, readRetry(err))
	}
	return h.units.Exhausted(ctx, run)
}

func readRetry(err error) time.Duration {
	var stop *budgetStopError
	if errors.As(err, &stop) {
		return stop.delay
	}
	return time.Minute
}
