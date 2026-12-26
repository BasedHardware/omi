package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type signalHandler func(context.Context) queue.Outcome

func (h signalHandler) Work(ctx context.Context, _ *queue.Run) queue.Outcome {
	return h(ctx)
}

func (signalHandler) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

// Signal only this test process, after the real queue has leased the job.
func TestSIGTERMDuringClaim(t *testing.T) {
	for _, stall := range []bool{false, true} {
		name, grace := "finish", drainTime
		if stall {
			name, grace = "refund", 50*time.Millisecond
		}
		t.Run(name, func(t *testing.T) {
			r := openRig(t, true)
			job, err := messagingmaint.NewJob(messagingmaint.TickAt(time.Now()))
			if err != nil {
				t.Fatal(err)
			}
			if _, err = r.jobs.Enqueue(t.Context(), job); err != nil {
				t.Fatal(err)
			}
			parent, cancel := context.WithTimeout(t.Context(), 15*time.Second)
			defer cancel()
			ctx, stop := signal.NotifyContext(parent, syscall.SIGTERM)
			defer stop()
			handler := signalHandler(func(run context.Context) queue.Outcome {
				if signalErr := syscall.Kill(os.Getpid(), syscall.SIGTERM); signalErr != nil {
					t.Error(signalErr)
					return queue.Abort()
				}
				<-ctx.Done()
				if stall {
					<-run.Done()
					return queue.Abort()
				}
				return queue.Done()
			})
			d := deps{clock: clock.System{}, log: slog.New(slog.DiscardHandler)}
			_, err = work(ctx, d, r.jobs, map[string]queue.Handler{job.Kind: handler}, job.Key, grace)
			if !errors.Is(ctx.Err(), context.Canceled) || !errors.Is(err, context.Canceled) {
				t.Fatalf("expected signal cancellation, got %v, work error %v", ctx.Err(), err)
			}
			got, getErr := r.jobs.Get(t.Context(), job.Key)
			if getErr != nil {
				t.Fatal(getErr)
			}
			if stall {
				if reasonOf(err) != reasonDrain || !errors.Is(err, context.DeadlineExceeded) || got.State != queue.StateReady || got.Attempts != 0 {
					t.Fatalf("failed drain: %v, state %s, attempts %d", err, got.State, got.Attempts)
				}
			} else if reasonOf(err) != reasonTimeout || got.State != queue.StateCompleted || got.Attempts != 1 {
				t.Fatalf("clean drain: %v, state %s, attempts %d", err, got.State, got.Attempts)
			}
		})
	}
}
