package messagingmaint

import (
	"context"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Admitter is what admission needs from the queue.
type Admitter interface {
	Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error
}

// Service admits one cleanup job per tick and handles it. Every dependency is a field:
// nothing is reached through a global.
type Service struct {
	queue  Admitter
	store  Store
	clock  clock.Clock
	config Config
}

// New checks the dependencies. A service cannot exist without a store, a clock and a
// budget, and its retention is at or above the floor by construction (rules.Retention).
func New(q Admitter, store Store, c clock.Clock, cfg Config) (*Service, error) {
	if q == nil || store == nil || c == nil || cfg.Budget.Limit() < 1 {
		return nil, ErrInvalid
	}
	return &Service{queue: q, store: store, clock: c, config: cfg}, nil
}

// Admit enqueues the cleanup of a tick. Admitting the same tick again returns the first
// job, whatever state it is in.
func (s *Service) Admit(ctx context.Context, tick Tick) (queue.Job, error) {
	job, err := NewJob(tick)
	if err != nil {
		return queue.Job{}, err
	}
	var admitted queue.Job
	err = s.queue.Tenant(ctx, Tenant, func(sc *queue.Scope) error {
		enqueued, _, enqueueErr := sc.Enqueue(ctx, job)
		if enqueueErr != nil {
			return fmt.Errorf("admit cleanup: %w", enqueueErr)
		}
		admitted = enqueued
		return nil
	})
	return admitted, err
}

// Work runs the passes the job has not finished, saving the receipt after each, so a retry
// resumes at the pass that failed and the receipt adds up across attempts.
func (s *Service) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	job := r.Job()
	if _, err := Input(job.Meta); err != nil {
		return queue.Fail(CauseInputUnreadable)
	}
	passes, err := remaining(job.Step)
	if err != nil {
		return queue.Fail(CauseInputUnreadable)
	}
	receipt, _ := Stored(job.Checkpoint)
	now := s.clock.Now()
	receipt.begin(s.config, now)
	cut := s.config.cut(now)
	for _, pass := range passes {
		tally, sweepErr := s.sweep(ctx, r, pass, cut)
		receipt.add(pass, tally)
		step := following(pass)
		if sweepErr != nil {
			step = string(pass)
		}
		if step == StepSwept {
			break
		}
		checkpoint, encodeErr := Checkpoint(receipt)
		if encodeErr != nil {
			return queue.Fail(CauseStepFailed)
		}
		if saveErr := r.Save(ctx, step, checkpoint); saveErr != nil {
			return queue.FromError(saveErr, CauseStepFailed)
		}
		if sweepErr != nil {
			return queue.FromError(sweepErr, CauseStepFailed)
		}
	}
	checkpoint, err := Checkpoint(receipt)
	if err != nil {
		return queue.Fail(CauseStepFailed)
	}
	return queue.DoneAt(StepSwept, checkpoint)
}

// Exhausted parks a job whose attempts ran out. The cleanup holds nothing outside the
// queue that needs settling: what it deleted is deleted, the checkpoint says how far it
// got, and the next tick's job sweeps whatever remains.
func (*Service) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

// sweep runs one pass: page through its candidates oldest first, remove what the rule
// allows, and stop when the budget is spent or the candidates run out. Each page is one
// guard, so an account erase never waits on more than a page.
func (s *Service) sweep(ctx context.Context, r *queue.Run, pass Pass, cut Cut) (Tally, error) {
	defer r.Observe(string(pass))()
	var tally Tally
	var cursor Cursor
	for {
		size := s.config.Budget.Next(tally.Removed, tally.Examined)
		if size == 0 {
			return tally, nil
		}
		full := false
		err := r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
			page, pageErr := s.store.Candidates(ctx, g, Query{Pass: pass, Cut: cut, After: cursor, Limit: size})
			if pageErr != nil {
				return pageErr
			}
			for _, candidate := range page {
				disposition, settleErr := s.settle(ctx, g, candidate, cut)
				if settleErr != nil {
					return settleErr
				}
				tally.count(disposition, candidate.At)
				cursor = Cursor{At: candidate.At, Path: candidate.Path}
			}
			full = len(page) >= size
			return nil
		})
		if err != nil {
			return tally, err
		}
		if !full {
			tally.Exhausted = true
			return tally, nil
		}
	}
}

// settle decides one candidate and removes it when the rule says so.
func (s *Service) settle(ctx context.Context, g queue.Guarded, c Candidate, cut Cut) (Disposition, error) {
	verdict, owner := Decide(c, cut)
	if verdict != rules.Remove {
		return FromVerdict(verdict), nil
	}
	c.Owner = owner
	return s.store.Remove(ctx, g, c, cut)
}
