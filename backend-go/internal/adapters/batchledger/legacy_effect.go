package batchledger

import (
	"context"
	"math"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ApplyCompletion preserves the legacy aggregate outcome API. Its effect
// receipt and billing are atomic, and a modern completion remains authoritative.
func (l *Ledger) ApplyCompletion(ctx context.Context, g queue.Guarded, effect batch.CompletionEffect) (batch.EffectReceipt, error) {
	d := effect.Decision
	if !d.Ready || d.Held || d.ChargedSeconds < 0 || d.ChargedSeconds >= 1<<53 || math.IsNaN(d.ChargedSeconds) {
		return batch.EffectReceipt{}, ErrInput
	}
	return l.applyLegacy(ctx, g, effect.ID, effect.Digest, d.ConversationIDs, d.ChargedSeconds,
		func(t transaction, _ docstore.Ref, row contentRow) (map[string]any, error) {
			if row.Status == "completed" || row.Status == "partial" {
				return nil, ErrConflict
			}
			now := l.clock.Now().UTC()
			usage := rules.SettleUsage(rules.UsageInput{Now: now, SpeechSeconds: d.ChargedSeconds})
			if usage.BilledSeconds > 0 {
				if l.config.CompletionBilling == nil {
					return nil, ErrProjectionDeferred
				}
				if err := l.config.CompletionBilling.CommitBatchUsage(t.tx, batch.CompletionReceipt{
					Authority: effect.ID.Authority, Usage: usage, UsagePeriod: d.UsagePeriod,
				}); err != nil {
					return nil, err
				}
			}
			status := batch.PhoneStatus{Poll: rules.PhonePoll{Access: rules.PollAllowed, Status: rules.PhoneCompleted,
				JobID: effect.ID.Authority.UploadID, CompletedAt: &now, IncludeCompletedAt: true,
				Result: &rules.ContentResult{UpdatedMemories: d.ConversationIDs}}}
			fields := phoneFields(1, status, slices.Concat(effect.ID.Authority.ConversationIDs, d.ConversationIDs))
			fields["status"] = "completed"
			fields["batch_go.completed_version"] = 1
			fields["usage_committed_seconds"], fields["usage_committed_at"] = d.ChargedSeconds, now
			return fields, nil
		})
}

// PublishStatus binds the legacy effect identity to its polling view. Terminal
// status is owned by ApplyCompletion or the sequenced completion path.
func (l *Ledger) PublishStatus(ctx context.Context, g queue.Guarded, effect batch.StatusEffect) (batch.EffectReceipt, error) {
	d := effect.Decision
	status := rules.PhoneStatus(d.Status)
	if !d.Found || d.PollAfter < 0 || (status != rules.PhoneQueued && status != rules.PhoneProcessing && status != rules.PhoneFailed) {
		return batch.EffectReceipt{}, ErrInput
	}
	return l.applyLegacy(ctx, g, effect.ID, effect.Digest, d.ConversationIDs, 0,
		func(_ transaction, _ docstore.Ref, row contentRow) (map[string]any, error) {
			if row.Status == "completed" || row.Status == "partial" || row.Go.CompletedVersion > 0 {
				return nil, ErrConflict
			}
			poll := batch.PhoneStatus{Poll: rules.PhonePoll{Access: rules.PollAllowed, JobID: effect.ID.Authority.UploadID,
				Status: status, Reason: rules.StatusReason(d.Reason), TotalFiles: d.TotalFiles,
				PollAfterMS: int(d.PollAfter / time.Millisecond)}}
			return map[string]any{"batch_go.status": poll.LedgerFields()}, nil
		})
}

func (l *Ledger) applyLegacy(ctx context.Context, g queue.Guarded, id batch.EffectID, digest string, subjects []string, speech float64,
	apply func(transaction, docstore.Ref, contentRow) (map[string]any, error),
) (batch.EffectReceipt, error) {
	if id.SegmentID == "" || id.PartID == "" || digest == "" {
		return batch.EffectReceipt{}, ErrInput
	}
	auth := id.Authority
	auth.ConversationIDs = slices.Concat(auth.ConversationIDs, subjects)
	key := ownerKey(id.SegmentID + "\x00" + id.PartID)
	receipt := batch.EffectReceipt{ID: id, Digest: digest, SpeechSeconds: speech}
	err := l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		receipt.Changed = false
		if err := l.check(t, auth); err != nil {
			return err
		}
		row, ref, err := l.statusRow(t, auth)
		if err != nil {
			return err
		}
		if row.Go.PrivacyBlocked || row.Status == "owner_cancelled" {
			return queue.ErrErased
		}
		if prior, ok := row.Go.LegacyEffects[key]; ok {
			if prior != digest {
				return ErrConflict
			}
			return nil
		}
		if row.Go.StatusVersion > 0 {
			return ErrConflict
		}
		fields, err := apply(t, ref, row)
		if err != nil {
			return err
		}
		fields["batch_go.legacy_effects."+key] = digest
		t.counts.writes++
		receipt.Changed = true
		return t.tx.Update(ref, fields)
	})
	return receipt, err
}
