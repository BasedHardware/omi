package queue

import (
	"context"
	"errors"
	"testing"
	"time"
)

func TestTakeoverDuringShutdown(t *testing.T) {
	t.Parallel()
	for _, cut := range []string{"before_stop", "during_drain"} {
		t.Run(cut, func(t *testing.T) {
			t.Parallel()
			ctx, s := testStore(t)
			// Keep the dispatcher and heartbeat from competing with the takeover.
			s.cfg.Workers = 1
			s.renewHook = func(ctx context.Context, _ lease) error { <-ctx.Done(); return ctx.Err() }
			saved := make(chan int64, 1)
			w, reports := run(t, ctx, s, funcHandler{work: func(work context.Context, r *Run) Outcome {
				if err := r.Save(work, "late", []byte("42")); err != nil {
					t.Error(err)
					return Abort()
				}
				saved <- r.Job().Token
				<-work.Done()
				return DoneAt("late", []byte("99"))
			}})
			enqueue(t, ctx, s, demo("job", "tenant"))
			var token int64
			select {
			case token = <-saved:
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}

			grace, cancel := context.WithCancel(ctx)
			defer cancel()
			drained := make(chan error, 1)
			if cut == "during_drain" {
				go func() { drained <- w.Drain(grace) }()
				<-w.done // intake stopped, original claim in the drain snapshot
			}
			due(t, ctx, s, "job")
			next := leaseExternal(t, ctx, s)
			if next.Token <= token || next.Attempts != 2 || string(next.Checkpoint) != "42" {
				t.Fatalf("takeover: %+v", next)
			}
			if cut == "during_drain" {
				cancel()
				if err := <-drained; !errors.Is(err, context.Canceled) {
					t.Fatalf("drain: %v", err)
				}
			}
			w.Stop()
			j := assertExternalFilterJob(t, ctx, s, "job", StateLeased, 2)
			if j.Token != next.Token || string(j.Checkpoint) != "42" || len(reports.all()) != 0 {
				t.Fatalf("after shutdown: %+v reports %v", j, reports.all())
			}
			if err := s.SettleExternal(ctx, j.Key, next.Token, Done()); err != nil {
				t.Fatal(err)
			}
			assertExternalFilterJob(t, ctx, s, j.Key, StateCompleted, 2)
		})
	}
}

func TestExternalRetryReplayAtExhaustion(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "tenant"))
	var previous int64
	for attempt := 1; attempt <= s.cfg.MaxAttempts; attempt++ {
		current := leaseExternal(t, ctx, s)
		if current.Attempts != attempt || current.Token <= previous || current.ReconcileCause != nil {
			t.Fatalf("work attempt %d: %+v", attempt, current)
		}
		retry := Retry("transport", time.Hour)
		if previous != 0 {
			if err := s.SettleExternal(ctx, current.Key, previous, retry); !errors.Is(err, ErrLease) {
				t.Fatalf("superseded retry: %v", err)
			}
		}
		// Even the last attempt can settle after expiry until another claim wins.
		due(t, ctx, s, current.Key)
		if err := s.SettleExternal(ctx, current.Key, current.Token, retry); err != nil {
			t.Fatal(err)
		}
		for _, replay := range []Outcome{retry, DoneAt("late", []byte("99"))} {
			if err := s.SettleExternal(ctx, current.Key, current.Token, replay); !errors.Is(err, ErrLease) {
				t.Fatalf("attempt %d replay %T: %v", attempt, replay, err)
			}
		}
		if attempt < s.cfg.MaxAttempts {
			j := assertExternalFilterJob(t, ctx, s, current.Key, StateWaiting, attempt)
			if j.Outcome != nil || j.Reason == nil || *j.Reason != "transport" {
				t.Fatalf("early exhaustion: %+v", j)
			}
			due(t, ctx, s, current.Key)
		}
		previous = current.Token
	}
	j := assertExternalFilterJob(t, ctx, s, "job", StateParked, s.cfg.MaxAttempts)
	if j.Outcome == nil || *j.Outcome != TerminalFailure || j.Reason == nil || *j.Reason != "transport" || j.BudgetRequeues != 0 || j.Token != previous {
		t.Fatalf("terminal job: %+v", j)
	}
	if _, err := tryClaim(ctx, s); !errors.Is(err, ErrAbsent) {
		t.Fatalf("claim after exhaustion: %v", err)
	}
}
