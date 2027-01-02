package queue

import (
	"context"
	"errors"
	"testing"
	"time"
)

func TestCrashingHeadReleasesLaneAfterAttemptBudget(t *testing.T) {
	for _, failure := range []error{errHandlerPanic, errNoOutcome} {
		t.Run(failure.Error(), func(t *testing.T) {
			ctx, s := testStore(t)
			enqueue(t, ctx, s, inLane(demo("head", "owner"), "recording", time.Unix(1, 0)))
			enqueue(t, ctx, s, inLane(demo("next", "owner"), "recording", time.Unix(2, 0)))
			h := funcHandler{work: func(context.Context, *Run) Outcome {
				if errors.Is(failure, errHandlerPanic) {
					panic("bad input")
				}
				return nil
			}}
			for range s.cfg.MaxAttempts {
				r := claim(t, ctx, s)
				r.handler = h
				if err := r.step(ctx); r.job.Key != "head" || !errors.Is(err, failure) {
					t.Fatalf("step %s: %v", r.job.Key, err)
				}
				due(t, ctx, s, "head")
			}
			r := claim(t, ctx, s)
			if r.job.Key != "head" || r.job.intent == nil || *r.job.intent != CauseHandlerPanic || !r.job.intentTransient {
				t.Fatalf("want crash reconciliation, claimed %s with intent %v", r.job.Key, r.job.intent)
			}
			if err := r.step(ctx); err != nil {
				t.Fatal(err)
			}
			if next := claim(t, ctx, s); next.job.Key != "next" {
				t.Fatalf("claimed %s after parking head", next.job.Key)
			}
		})
	}
}

// Reconciling a gated job without its secret would lose the caller's own vendor key.
func TestGatedJobThatCrashesOnItsLastAttemptWaitsForItsSecret(t *testing.T) {
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "owner"))
	for range s.cfg.MaxAttempts {
		r := claim(t, ctx, s)
		r.job.Gated = true
		r.handler = funcHandler{work: func(context.Context, *Run) Outcome { panic("bad input") }}
		if err := r.step(ctx); !errors.Is(err, errHandlerPanic) {
			t.Fatal(err)
		}
		var blocked bool
		if err := s.pool.QueryRow(ctx, `SELECT state='blocked' AND intent IS NULL FROM queue_jobs WHERE job_key='job'`).Scan(&blocked); err != nil || !blocked {
			t.Fatalf("attempt %d: blocked=%v err=%v", r.job.Attempts, blocked, err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE queue_jobs SET state='waiting',ready_at=clock_timestamp() WHERE job_key='job'`); err != nil {
			t.Fatal(err)
		}
	}
}

func TestLateActivationPreservesInitializationRecovery(t *testing.T) {
	ctx, s := testStore(t)
	n := demo("binding", "owner")
	n.Initializing = true
	enqueue(t, ctx, s, n)
	due(t, ctx, s, n.Key)
	h := funcHandler{
		work:      func(context.Context, *Run) Outcome { return Retry("transport", 0) },
		exhausted: func(context.Context, *Reconcile) Resolution { return RecoverInitialization(false) },
	}
	for range s.cfg.MaxAttempts {
		r := claim(t, ctx, s)
		r.handler = h
		if err := r.step(ctx); err != nil {
			t.Fatal(err)
		}
		due(t, ctx, s, n.Key)
	}

	// Admission binds the subject after the worker deferred its binding check.
	if err := s.Tenant(ctx, n.Tenant, func(sc *Scope) error {
		return sc.Activate(ctx, n.Key)
	}); err != nil {
		t.Fatal(err)
	}
	r := claim(t, ctx, s)
	if !r.job.Initializing || r.job.intent == nil {
		t.Fatalf("lost binding recovery: initializing=%v intent=%v", r.job.Initializing, r.job.intent)
	}
	h.exhausted = func(context.Context, *Reconcile) Resolution { return RecoverInitialization(true) }
	r.handler = h
	if err := r.step(ctx); err != nil {
		t.Fatal(err)
	}
	work := claim(t, ctx, s)
	if work.job.Initializing || work.job.intent != nil || work.job.Attempts != 1 {
		t.Fatalf("bound job did not start fresh: %+v", work.job)
	}
}

func TestUndecidedInitializationIsBoundedAndRedriveResumesIt(t *testing.T) {
	ctx, s := testStore(t)
	n := demo("binding", "owner")
	n.Initializing = true
	enqueue(t, ctx, s, n)
	h := funcHandler{
		work:      func(context.Context, *Run) Outcome { return Retry("transport", 0) },
		exhausted: func(context.Context, *Reconcile) Resolution { return RecoverInitialization(false) },
	}
	step := func() Job {
		due(t, ctx, s, n.Key)
		r := claim(t, ctx, s)
		r.handler = h
		if err := r.step(ctx); err != nil {
			t.Fatal(err)
		}
		j, err := s.Get(ctx, n.Key)
		if err != nil {
			t.Fatal(err)
		}
		return j
	}
	var j Job
	for range s.cfg.MaxAttempts {
		j = step()
	}
	for tries := 1; tries < s.cfg.ReconcileMax; tries++ {
		var floor bool
		if err := s.pool.QueryRow(ctx, `SELECT ready_at>clock_timestamp()+interval '20 seconds' FROM queue_jobs WHERE job_key=$1`, n.Key).Scan(&floor); err != nil {
			t.Fatal(err)
		}
		if j.State != StateWaiting || j.ReconcileAttempts != tries || !j.Initializing || !floor {
			t.Fatalf("undecided try %d: floor=%v %+v", tries, floor, j)
		}
		j = step()
	}
	if j.State != StateParked || j.Reason == nil || *j.Reason != CauseReconcileExhausted || !j.Initializing {
		t.Fatalf("an undecided initialization must park for repair: %+v", j)
	}
	if err := s.Redrive(ctx, n.Key); err != nil {
		t.Fatal(err)
	}
	h.exhausted = func(context.Context, *Reconcile) Resolution { return RecoverInitialization(true) }
	if j = step(); j.State != StateReady || j.Initializing || j.ReconcileAttempts != 0 {
		t.Fatalf("a redrive must resume the initialization decision: %+v", j)
	}
}
