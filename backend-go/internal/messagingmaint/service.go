package messagingmaint

import (
	"context"
	"errors"
	"fmt"
	"time"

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
	tick, err := Input(job.Meta)
	if err != nil || job.Key != Key(tick) || job.Tenant != Tenant {
		return queue.Fail(CauseInputUnreadable)
	}
	passes, err := remaining(job.Step)
	if err != nil {
		return queue.Fail(CauseInputUnreadable)
	}
	receipt, startErr := s.start(ctx, r, tick)
	if startErr != nil {
		if errors.Is(startErr, ErrInvalid) {
			return queue.Fail(CauseInputUnreadable)
		}
		return queue.FromError(startErr, CauseStepFailed)
	}
	cut := s.config.cut(receipt.Now)
	for _, pass := range passes {
		tally, stopped, sweepErr := s.sweep(ctx, r, pass, cut, receipt.Passes[pass], receipt.Positions[pass])
		receipt.add(pass, tally)
		receipt.stopped(pass, stopped)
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

// start pins the window before any Firestore write. A retry may spend only
// the balance of the policy saved for this tick. The first attempt takes over the positions
// the previous run left, so rows that are kept cannot hold every tick on the same prefix.
func (s *Service) start(ctx context.Context, r *queue.Run, tick Tick) (Receipt, error) {
	job := r.Job()
	if string(job.Checkpoint) == "null" && job.Step == string(PassProofs) {
		var receipt Receipt
		receipt.begin(s.config, s.clock.Now())
		positions, err := s.positions(ctx, tick)
		if err != nil {
			return Receipt{}, err
		}
		for pass, position := range positions {
			receipt.stopped(pass, position)
		}
		initial, err := Checkpoint(receipt)
		if err != nil {
			return Receipt{}, err
		}
		return receipt, r.Save(ctx, job.Step, initial)
	}
	receipt, ok := Stored(job.Checkpoint)
	if !ok || receipt.RetentionDays != s.config.Retention.Days() || receipt.Limit != s.config.Budget.Limit() || receipt.Examine != s.config.Budget.Examine() {
		return Receipt{}, ErrInvalid
	}
	// Completed passes have tallies, later passes cannot have run yet.
	before := true
	for _, pass := range Passes() {
		if string(pass) == job.Step {
			before = false
			continue
		}
		if _, done := receipt.Passes[pass]; done != before {
			return Receipt{}, ErrInvalid
		}
	}
	receipt.Attempts++
	return receipt, nil
}

// maxGap is how many hourly ticks back a run looks for the previous receipt. After a longer
// gap every pass starts over, which only costs a fresh walk.
const maxGap = 24

// positions returns where the latest earlier run stopped. It runs in Work, not at admission:
// the lane has then settled every earlier tick, so the receipt is final.
func (s *Service) positions(ctx context.Context, tick Tick) (map[Pass]Position, error) {
	var found map[Pass]Position
	err := s.queue.Tenant(ctx, Tenant, func(sc *queue.Scope) error {
		for n := 1; n <= maxGap; n++ {
			job, err := sc.Get(ctx, Key(tick.before(n)))
			if errors.Is(err, queue.ErrAbsent) {
				continue
			}
			if err != nil {
				return fmt.Errorf("read earlier cleanup: %w", err)
			}
			// A job that parked before its first attempt has no receipt to continue.
			if receipt, ok := Stored(job.Checkpoint); ok {
				found = receipt.Positions
				return nil
			}
		}
		return nil
	})
	return found, err
}

// Exhausted parks a job whose attempts ran out. The cleanup holds nothing outside the
// queue that needs settling: what it deleted is deleted, the checkpoint says how far it
// got, and the next tick's job sweeps whatever remains.
func (*Service) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

// sweep runs one pass: page through its candidates oldest first, remove what the rule
// allows, and stop when the budget is spent or the candidates run out. Each page is one
// guard, so an account erase never waits on more than a page. It starts at from and returns
// where it stopped, zero once the candidates ran out.
func (s *Service) sweep(ctx context.Context, r *queue.Run, pass Pass, cut Cut, prior Tally, from Position) (Tally, Position, error) {
	defer r.Observe(string(pass))()
	w := walk{position: from, cursor: Cursor{At: from.At}, from: from.At, skip: from.Tied}
	for {
		size := s.config.Budget.Next(prior.Removed+w.tally.Removed, prior.Examined+w.tally.Examined)
		if size == 0 {
			return w.tally, w.position, nil
		}
		full := false
		err := r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
			page, pageErr := s.store.Candidates(ctx, g, Query{Pass: pass, Cut: cut, After: w.cursor, Limit: size})
			if pageErr != nil {
				return pageErr
			}
			full = len(page) >= size
			return s.settlePage(ctx, g, page, cut, &w)
		})
		if err != nil {
			return w.tally, w.position, err
		}
		if !full {
			w.tally.Exhausted = true
			return w.tally, Position{}, nil
		}
	}
}

// walk is one attempt's progress through a pass.
type walk struct {
	tally    Tally
	position Position
	cursor   Cursor
	// skip is how many rows at from an earlier attempt or tick already left in place. They
	// are read again only to step over them, and do not count against the budget.
	from time.Time
	skip int
}

func (s *Service) settlePage(ctx context.Context, g queue.Guarded, page []Candidate, cut Cut, w *walk) error {
	for _, candidate := range page {
		if w.skip > 0 && candidate.At.Equal(w.from) {
			w.skip--
		} else {
			disposition, err := s.settle(ctx, g, candidate, cut)
			if err != nil {
				return err
			}
			w.tally.count(disposition, candidate.At)
			w.position.advance(disposition, candidate.At)
		}
		w.cursor = Cursor{At: candidate.At, Path: candidate.Path}
	}
	return nil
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
