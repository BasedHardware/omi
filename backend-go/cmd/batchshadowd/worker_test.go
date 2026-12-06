package main

import (
	"context"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestBudgetQueryFailureDoesNotRefundTheWorkAttempt(t *testing.T) {
	t.Parallel()
	policy := queuetest.Policy()
	policy.Backoff = time.Minute
	h := queuetest.Open(t, policy, shadowKinds()...)
	// Leave the budget table absent to fail its Postgres query.
	budget := workerTestBudget(t, h, 2)
	key := enqueueWorkerTestJob(t, h)
	h.Start(map[string]queue.Handler{batchunit.Kind: cohortHandler{
		cohort: []string{"owner"}, budget: budget,
	}})

	job := h.Until(key, "budget query fails the work attempt", func(j queue.Job) bool { return j.State == queue.StateWaiting })
	if job.Attempts != 1 || job.Reason == nil || *job.Reason != batchunit.CauseStepFailed {
		t.Fatalf("budget query error: attempts=%d, reason=%v", job.Attempts, job.Reason)
	}
}

func TestReconcileKeepsTheBudgetStopCauseAndDelay(t *testing.T) {
	t.Parallel()
	policy := queuetest.Policy()
	policy.MaxAttempts = 1
	h := queuetest.Open(t, policy, shadowKinds()...)
	budget := workerTestBudget(t, h, 1)
	if _, err := budget.pool.Exec(t.Context(), migrateBudgetSQL); err != nil {
		t.Fatal(err)
	}
	key := enqueueWorkerTestJob(t, h)
	handler := cohortHandler{cohort: []string{"owner"}, budget: budget, units: &batchunit.Service{
		Speech: budgetSpeech{recoveryReads{budget: budget}},
	}}
	h.Start(map[string]queue.Handler{batchunit.Kind: exhaustThenRecover{cohortHandler: handler}})

	job := h.Until(key, "recovery waits for the read budget", func(j queue.Job) bool {
		return j.ReconcileAttempts == 1 && j.State == queue.StateWaiting
	})
	if job.Reason == nil || *job.Reason != causeBudgetStopped {
		t.Fatalf("reconciliation reason = %v, want budget stop", job.Reason)
	}
	var delayed bool
	if err := budget.pool.QueryRow(t.Context(), `SELECT ready_at > statement_timestamp()+interval '1 hour'
FROM queue_jobs WHERE job_key=$1`, key).Scan(&delayed); err != nil || !delayed {
		t.Fatalf("reconciliation did not wait for the daily reset: %v", err)
	}
}

func workerTestBudget(t *testing.T, h *queuetest.Harness, day int) *readBudget {
	t.Helper()
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return &readBudget{pool: pool, clock: clock.Fixed{T: time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)},
		hour: 10, day: day, metrics: newMetrics()}
}

func enqueueWorkerTestJob(t *testing.T, h *queuetest.Harness) string {
	t.Helper()
	job, err := batchunit.NewJob("job", "owner", batchunit.Unit{
		ID: "unit", Source: batchunit.Source{Ref: "py:unit"}, OrderAt: time.Now(),
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := h.Store.Enqueue(t.Context(), job); err != nil {
		t.Fatal(err)
	}
	return "job"
}

type exhaustThenRecover struct{ cohortHandler }

func (exhaustThenRecover) Work(context.Context, *queue.Run) queue.Outcome {
	return queue.Retry(batchunit.CauseStepFailed, 0)
}

type recoveryReads struct {
	batchunit.Speech
	budget *readBudget
}

func (r recoveryReads) Recover(ctx context.Context, _ queue.Guarded, _ batchunit.Request) (batchunit.Transcript, error) {
	// Preflight observed room for the first read. Recovery can use that final
	// allowance on its deletion check and then hit the cap at the job lookup.
	if _, err := r.budget.reserve(ctx, 1); err != nil {
		return batchunit.Transcript{}, err
	}
	_, err := r.budget.reserve(ctx, 1)
	return batchunit.Transcript{}, err
}
