package batch

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CommitStore is the commit slice of Store. The adapter locks the owner before
// storing the receipt and reading the snapshot. Appends, the committed unit
// states, and the new cursor are one write, with unique owner/sequence and
// predecessor checks. It reuses the existing result and chain on receipt replay.
//
// Until CommitResult exposes the requested unit's committed state separately,
// PendingProjection must also include its replay entry if already projected.
// Its sequence at or below Decision.Head.ProjectedSequence proves it needs no job.
type CommitStore interface {
	Commit(ctx context.Context, g queue.Guarded, request CommitRequest, decide CommitRule) (CommitResult, error)
}

// CommitHandler settles result receipts and hands durable log entries to the
// next stage. Policy is supplied by the caller and never read from the process.
type CommitHandler struct {
	Store        CommitStore
	Policy       rules.MergePolicy
	Clock        clock.Clock
	RecheckAfter time.Duration
}

// Work performs one owner-locked drain. A lease lost after the append leaves
// the next claim to find the committed entry and create the same successor key.
func (h CommitHandler) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	defer run.Observe(StepCommit)()
	job, err := DecodeJob(run.Job())
	if err != nil || job.Kind != KindCommit {
		return queue.Fail(CauseInvalidJob)
	}
	request := CommitRequest{
		Key:     UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID},
		Receipt: *job.CommitReceipt,
		Policy:  h.Policy,
	}
	var result CommitResult
	err = run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var commitErr error
		result, commitErr = h.Store.Commit(ctx, g, request, rules.NextCommits)
		return commitErr
	})
	if errors.Is(err, queue.ErrErased) {
		return queue.Fence(CauseStepFailed)
	}
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	return h.finish(request.Key, result)
}

func (h CommitHandler) finish(key UnitKey, result CommitResult) queue.Outcome {
	needsProject := slices.Concat(result.PendingProjection, result.Decision.Appends)
	committed := slices.ContainsFunc(needsProject, func(entry rules.LogEntry) bool { return entry.Unit == key })
	if !committed {
		// backend/utils/batch_pipeline/merge.py:605-612,625-626: preserve the
		// database-derived head wait in the queue, refunding this claim.
		return queue.Yield(CauseHeadWait, h.waitDelay(result.Decision.WakeAt))
	}
	next, err := projectSuccessors(key, result.Decision.Head.ProjectedSequence, needsProject)
	if err != nil {
		return queue.Fail(CauseStepFailed)
	}
	// B18/B21: projection consumes this sequence and its predecessor. A
	// successful queue completion cannot come apart from successor insertion.
	return queue.DoneThen(StepSettled, nil, next...)
}

func (h CommitHandler) waitDelay(wakeAt time.Time) time.Duration {
	if !wakeAt.IsZero() {
		// Yield currently accepts a relative delay. Keep at least one queue
		// microsecond so a due wake never becomes a default backoff.
		return max(wakeAt.Sub(h.Clock.Now()), time.Microsecond)
	}
	if h.RecheckAfter > 0 {
		return max(h.RecheckAfter, time.Microsecond)
	}
	// A depth hold or strict ordering with no timer can clear after another
	// job makes progress. The commit obligation itself remains discoverable.
	return time.Minute
}

func projectSuccessors(key UnitKey, projectedSequence int64, entries []rules.LogEntry) ([]queue.NewJob, error) {
	var jobs []queue.NewJob
	seen := make(map[UnitKey]struct{})
	for _, entry := range entries {
		if entry.Unit.OwnerID != key.OwnerID || entry.Unit.Epoch != key.Epoch || entry.Sequence <= 0 {
			return nil, ErrInvalidJob
		}
		if _, ok := seen[entry.Unit]; ok || entry.Sequence <= projectedSequence {
			continue
		}
		job, err := NewJob(Job{
			Kind: KindProject, OwnerID: entry.Unit.OwnerID, Epoch: entry.Unit.Epoch,
			SegmentID: entry.Unit.SegmentID, LogSequence: entry.Sequence,
		})
		if err != nil {
			return nil, err
		}
		jobs = append(jobs, job)
		seen[entry.Unit] = struct{}{}
	}
	return jobs, nil
}

// Exhausted delegates to the queue's budget policy. Resolution cannot carry a
// continuation yet, so it cannot safely acknowledge a commit with successors.
func (CommitHandler) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}
