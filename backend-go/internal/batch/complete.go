package batch

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CompletionWorker settles a sibling-triggered upload transition. Prepare and
// FindCompletion bind the immutable intent before any usage step is issued.
type CompletionWorker struct {
	Inputs    CompletionInputs
	Ledger    ProjectionStatusLedger
	Usage     ProjectionUsage
	Retention ProjectionRetention
}

func (c CompletionWorker) work(ctx context.Context, run *queue.Run, job Job) queue.Outcome {
	if job.UploadID == "" {
		return queue.Fail(CauseInvalidJob)
	}
	var version int64
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var err error
		version, err = c.settle(ctx, g, job)
		return err
	})
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	return doneProjection(projectionCheckpoint{Stage: ProjectComplete, Sequence: job.LogSequence, Version: version})
}

func (c CompletionWorker) settle(ctx context.Context, g queue.Guarded, job Job) (int64, error) {
	owner := Owner{ID: job.OwnerID, Epoch: job.Epoch}
	snapshot, err := c.Inputs.LoadCompletion(ctx, g, owner, job.UploadID, job.LogSequence)
	if err != nil {
		return 0, err
	}
	if !validCompletionSnapshot(g, job, snapshot) {
		return 0, ErrProjectionInvariant
	}
	receipt, found, err := c.Ledger.FindCompletion(ctx, g, snapshot.Authority, job.LogSequence)
	if err != nil {
		return 0, err
	}
	if found {
		return c.finish(ctx, g, snapshot, receipt)
	}
	if snapshot.AwaitingFollowup {
		return 0, projectionWait(snapshot.Poll.Now, time.Time{})
	}
	return c.prepare(ctx, g, snapshot)
}

func validCompletionSnapshot(g queue.Guarded, job Job, snapshot CompletionSnapshot) bool {
	auth, upload := snapshot.Authority, snapshot.Settlement.Upload
	return g.Tenant() == job.OwnerID && auth.Owner == (Owner{ID: job.OwnerID, Epoch: job.Epoch}) &&
		auth.Owner.ID == upload.OwnerID && auth.Owner.Epoch == upload.Epoch && auth.UploadID == job.UploadID &&
		auth.UploadID == upload.UploadID && auth.ContentID != "" && auth.ContentID == upload.ContentID &&
		auth.PrivacyGeneration == upload.PrivacyGeneration && snapshot.SeenSequence == job.LogSequence &&
		snapshot.StatusVersion > 0 && snapshot.Poll.JobID == auth.UploadID
}

// A terminal partial keeps custody. The full result can acknowledge siblings
// separately after the receipted billing and status commit (projection.py:788-880).
func (c CompletionWorker) prepare(ctx context.Context, g queue.Guarded, snapshot CompletionSnapshot) (int64, error) {
	decision := rules.SettleSiblings(snapshot.Settlement)
	if decision.Result == nil || snapshot.Poll.Cancelled {
		err := PublishProjectionStatus(ctx, g, c.Ledger, snapshot.Authority, snapshot.StatusVersion, snapshot.Poll)
		return snapshot.StatusVersion, err
	}
	poll := completionPoll(snapshot.Poll, decision)
	status := derivePhoneStatus(poll)
	if status.Poll.Access != rules.PollAllowed {
		err := writePhoneStatus(ctx, g, c.Ledger, snapshot.Authority, snapshot.StatusVersion, status)
		return snapshot.StatusVersion, err
	}
	snapshot.Authority.ConversationIDs = slices.Concat(
		snapshot.Authority.ConversationIDs, decision.Result.NewMemories, decision.Result.UpdatedMemories,
	)
	usage := snapshot.Usage
	usage.ContentID = snapshot.Authority.ContentID
	usage.SpeechSeconds = decision.SpeechSeconds
	usage.PriorCharge = snapshot.Settlement.PriorCharge
	usage.PartialLedger = snapshot.Settlement.PartialLedger
	usage.Completed = snapshot.Settlement.Existing != nil && !usage.PartialLedger
	usage.ReplayPartial = decision.ReplayPartial
	usage.SourceDeleted = usage.SourceDeleted || decision.Result.Reason == rules.ReasonSourceDeleted
	receipt, err := c.Ledger.PrepareCompletion(ctx, g, CompletionWrite{
		Snapshot: snapshot, Decision: decision, Usage: rules.SettleUsage(usage), Status: status,
	})
	if err != nil {
		return 0, err
	}
	return c.finish(ctx, g, snapshot, receipt)
}

func completionPoll(poll rules.PhonePollInput, decision rules.SettlementDecision) rules.PhonePollInput {
	poll.Result = decision.Result
	poll.Ledger = rules.LedgerCompleted
	if decision.Partial {
		poll.Ledger = rules.LedgerPartial
	} else if poll.CompletedAt == nil {
		poll.CompletedAt = &poll.Now
	}
	return poll
}

func (c CompletionWorker) finish(ctx context.Context, g queue.Guarded, snapshot CompletionSnapshot, receipt CompletionReceipt) (int64, error) {
	if !validCompletionReceipt(snapshot, receipt) {
		return 0, ErrProjectionInvariant
	}
	// Python records ordinary fair use before completion and partial fair use
	// after it (projection.py:823-830,874-879). Retries use the saved once-keys.
	if !receipt.Decision.Partial {
		if err := c.recordFairUse(ctx, g, snapshot, receipt); err != nil {
			return 0, err
		}
	}
	if err := c.Ledger.CommitCompletion(ctx, g, receipt); err != nil {
		return 0, err
	}
	if receipt.Decision.Partial {
		return receipt.Version, c.recordFairUse(ctx, g, snapshot, receipt)
	}
	for _, id := range receipt.Decision.RetentionIDs {
		owner := receipt.Authority.Owner
		sibling := UnitKey{OwnerID: owner.ID, Epoch: owner.Epoch, SegmentID: id}
		if err := c.Retention.AcknowledgeRetention(ctx, g, receipt, sibling); err != nil {
			return 0, err
		}
	}
	return receipt.Version, nil
}

func (c CompletionWorker) recordFairUse(ctx context.Context, g queue.Guarded, snapshot CompletionSnapshot, receipt CompletionReceipt) error {
	if len(receipt.Usage.FairUse) == 0 {
		return nil
	}
	// Recompute only the replay window. An old once-key may have expired
	// since prepare, while the immutable accounting effect remains valid
	// (projection.py:397-415).
	replay := rules.SettleUsage(rules.UsageInput{
		ContentID: receipt.Authority.ContentID, Boundaries: receipt.Usage.Boundaries,
		PartialLedger: true, ReplayPartial: true, Now: snapshot.Usage.Now,
		RetentionSeconds: snapshot.Usage.RetentionSeconds,
	})
	if len(replay.FairUse) != 0 && c.Usage == nil {
		return ErrProjectionInvariant
	}
	for _, step := range replay.FairUse {
		if err := c.Usage.SettleUsage(ctx, g, receipt.Authority, step); err != nil {
			return err
		}
	}
	return nil
}

func validCompletionReceipt(snapshot CompletionSnapshot, receipt CompletionReceipt) bool {
	want, got := snapshot.Authority, receipt.Authority
	return receipt.Decision.Result != nil && receipt.Sequence == snapshot.SeenSequence && receipt.Version > 0 &&
		got.Owner == want.Owner && got.UploadID == want.UploadID && got.ContentID == want.ContentID &&
		got.PrivacyGeneration == want.PrivacyGeneration
}
