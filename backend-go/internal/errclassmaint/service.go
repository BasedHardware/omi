package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Service admits one job per tick and runs S6 under the queue guard.
type Service struct {
	queue    Admitter
	logs     LogReader
	baseline BaselineStore
	clock    clock.Clock
	config   Config
}

// New validates the attempt bounds before the host can admit a tick.
func New(q Admitter, logs LogReader, baseline BaselineStore, c clock.Clock, cfg Config) (*Service, error) {
	if q == nil || logs == nil || baseline == nil || c == nil || !cfg.valid() {
		return nil, ErrInvalid
	}
	return &Service{queue: q, logs: logs, baseline: baseline, clock: c, config: cfg}, nil
}

// Admit enqueues the shared tick key. A second admission returns the existing job.
func (s *Service) Admit(ctx context.Context, tick time.Time) (queue.Job, error) {
	job, err := NewJob(tick)
	if err != nil {
		return queue.Job{}, err
	}
	var admitted queue.Job
	err = s.queue.Tenant(ctx, Tenant, func(sc *queue.Scope) error {
		enqueued, _, enqueueErr := sc.Enqueue(ctx, job)
		admitted = enqueued
		return enqueueErr
	})
	return admitted, err
}

// Work records the sweep outcome even when Logging failed closed or Redis requires retry.
func (s *Service) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	job := r.Job()
	var in input
	if json.Unmarshal(job.Meta, &in) != nil || !tickValid(in.Tick) || job.Step != StepSweep {
		return queue.Fail(CauseRejected)
	}
	attempt, cancel := context.WithTimeout(ctx, s.config.Deadline)
	defer cancel()
	receipt := Receipt{
		Tick: in.Tick.UTC(), Now: s.clock.Now().UTC().Truncate(time.Microsecond), Outcome: SweepOK,
		Passes: make(map[Pass]PassReceipt, 2), Fired: []rules.Alert{},
	}
	entries, err := s.read(attempt, r, &receipt)
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	retryBaseline := false
	if receipt.Outcome == SweepOK {
		if err = s.evaluate(attempt, r, entries, &receipt); err != nil {
			return queue.FromError(err, CauseStepFailed)
		}
		retryBaseline = receipt.Outcome == SweepError
	}
	if ctx.Err() != nil {
		return queue.FromError(ctx.Err(), CauseStepFailed)
	}
	receipt.FinishedAt = s.clock.Now().UTC()
	checkpoint, err := json.Marshal(receipt)
	if err != nil {
		return queue.Fail(CauseStepFailed)
	}
	if !retryBaseline {
		return queue.DoneAt(StepSwept, checkpoint)
	}
	if err := r.Save(ctx, StepSweep, checkpoint); err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	return queue.Retry(CauseBaselineUnavailable, 0)
}

// Exhausted parks retryable baseline failures. The next scheduled tick re-observes the window.
func (*Service) Exhausted(context.Context, *queue.Reconcile) queue.Resolution { return queue.Park() }

func (s *Service) read(ctx context.Context, r *queue.Run, receipt *Receipt) ([]Entry, error) {
	start, end := rules.WindowBounds(receipt.Now)
	var entries []Entry
	for _, pass := range []Pass{MainPass, WarningPass} {
		read := LogRead{Stop: StopDeadline}
		if ctx.Err() == nil {
			err := r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
				var readErr error
				read, readErr = s.logs.Read(ctx, g, Query{
					Start: start, End: end, Pass: pass,
					Limit: s.config.Limit, Examine: s.config.Examine, Pages: s.config.pages(),
				})
				return readErr
			})
			if err != nil {
				return nil, err
			}
		}
		if errors.Is(ctx.Err(), context.Canceled) {
			return nil, ctx.Err()
		}
		if read.Stop == "" && errors.Is(ctx.Err(), context.DeadlineExceeded) {
			read.Stop = StopDeadline
		}
		if !read.Stop.valid() {
			read.Stop = StopRead
		}
		receipt.Passes[pass] = PassReceipt{Examined: len(read.Entries), Exhausted: read.Stop == "", Stop: read.Stop}
		receipt.Outcome = sweepOutcome(receipt.Outcome, read.Stop)
		entries = append(entries, read.Entries...)
	}
	receipt.LogEntries = len(entries)
	slices.SortStableFunc(entries, func(a, b Entry) int { return strings.Compare(a.Timestamp, b.Timestamp) })
	return entries, nil
}

func sweepOutcome(current SweepOutcome, stop Stop) SweepOutcome {
	switch stop {
	case StopPermission:
		return SweepDenied
	case "":
		return current
	case StopRead, StopDeadline:
		if current != SweepDenied {
			return SweepError
		}
	case StopPages, StopEntries:
		if current == SweepOK {
			return SweepTruncated
		}
	}
	return current
}

// Let the queue decide lease loss, cancellation and explicit adapter outcomes.
func interruptsJob(err error) bool {
	_, classified := errors.AsType[queue.Classified](err)
	return classified || errors.Is(err, queue.ErrLease) || errors.Is(err, context.Canceled)
}

func (s *Service) evaluate(ctx context.Context, r *queue.Run, entries []Entry, receipt *Receipt) error {
	observed := observations(entries)
	fingerprints := make(map[string]bool)
	for _, o := range observed {
		fingerprints[o.Fingerprint] = true
	}
	return r.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		snapshot, ops, err := s.baseline.Load(ctx, g, slices.Sorted(maps.Keys(fingerprints)))
		receipt.RedisOps += ops
		if err != nil {
			return baselineFailure(receipt, err)
		}
		result := rules.Evaluate(observed, snapshot.Baseline, receipt.Now)
		ops, err = s.baseline.Commit(ctx, g, snapshot, result, receipt.Now.Unix())
		receipt.RedisOps += ops
		if err != nil {
			return baselineFailure(receipt, err)
		}
		receipt.Classes, receipt.Fired = len(result.Records), result.Fired
		return nil
	})
}

// Only ordinary store failures get a retry receipt. Guard errors escape separately.
func baselineFailure(receipt *Receipt, err error) error {
	if interruptsJob(err) {
		return err
	}
	receipt.Outcome = SweepError
	return nil
}
