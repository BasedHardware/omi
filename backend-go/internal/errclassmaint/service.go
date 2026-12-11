package errclassmaint

import (
	"context"
	"encoding/json"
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
	var baselineErr error
	if receipt.Outcome == SweepOK {
		baselineErr = s.evaluate(attempt, r, entries, &receipt)
		if baselineErr != nil {
			receipt.Outcome = SweepError
		}
	}
	receipt.FinishedAt = s.clock.Now().UTC()
	checkpoint, err := json.Marshal(receipt)
	if err != nil {
		return queue.Fail(CauseStepFailed)
	}
	if baselineErr == nil {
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
				read = s.logs.Read(ctx, g, Query{
					Start: start, End: end, Pass: pass,
					Limit: s.config.Limit, Examine: s.config.Examine, Pages: s.config.pages(),
				})
				return nil
			})
			if err != nil && ctx.Err() == nil {
				return nil, err
			}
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
			return err
		}
		result := rules.Evaluate(observed, snapshot.Baseline, receipt.Now)
		ops, err = s.baseline.Commit(ctx, g, snapshot, result, receipt.Now.Unix())
		receipt.RedisOps += ops
		if err != nil {
			return err
		}
		receipt.Classes, receipt.Fired = len(result.Records), result.Fired
		return nil
	})
}
