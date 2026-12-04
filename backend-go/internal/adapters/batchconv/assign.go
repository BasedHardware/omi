package batchconv

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// AssignPart is the read-budget-preserving projection entry point. Discovery,
// incremental point reads, planning and application share one attempt. The
// split ports can validate a detached plan but must re-read its witnesses.
func (s Store) AssignPart(ctx context.Context, g queue.Guarded, input batch.AssignmentInput, assign batch.ProjectionAssignment) (batch.AssignmentReceipt, error) {
	id := batch.EffectID{
		Authority: input.Snapshot.Authority, SegmentID: input.Snapshot.Unit.Key.SegmentID, PartID: input.Part.ID,
	}
	id.Authority.ConversationIDs = append(append([]string{}, id.Authority.ConversationIDs...), input.Part.PrivacyConversationIDs...)
	return s.apply(ctx, g, id, "", func(r *Reader) (batch.ConversationWriteGroup, error) {
		plan, err := r.planPart(input, assign)
		if err != nil {
			return batch.ConversationWriteGroup{}, err
		}
		return bindPlan(id, input, plan)
	})
}

func (r *Reader) planPart(input batch.AssignmentInput, assign batch.ProjectionAssignment) (batch.AssignmentPlan, error) {
	if input.Part.Disposition != "" {
		return batch.AssignmentPlan{Group: batch.ConversationWriteGroup{
			Receipt: batch.AssignmentReceipt{Disposition: input.Part.Disposition},
		}}, nil
	}
	if assign == nil {
		return batch.AssignmentPlan{}, ErrPlan
	}
	filter, err := selection(batch.CandidateQuery{
		Authority: input.Snapshot.Authority, Unit: input.Snapshot.Unit, Part: input.Part, Policy: input.Policy,
	})
	if err != nil {
		return batch.AssignmentPlan{}, err
	}
	input.ReadSet, err = r.discover(filter)
	if err != nil {
		return batch.AssignmentPlan{}, err
	}
	seen := make(map[batch.ConversationRow]bool)
	for {
		plan, err := assign(input)
		if err != nil {
			return batch.AssignmentPlan{}, err
		}
		if len(plan.PointReads) == 0 {
			plan.Group.ReadSet = input.ReadSet
			return plan, nil
		}
		need := unseen(plan.PointReads, seen)
		if len(need) == 0 || len(seen) > 1024 {
			return batch.AssignmentPlan{}, ErrPlan
		}
		points, err := r.points(need)
		if err != nil {
			return batch.AssignmentPlan{}, err
		}
		input.ReadSet.Documents = append(input.ReadSet.Documents, points...)
	}
}

func unseen(rows []batch.ConversationRow, seen map[batch.ConversationRow]bool) []batch.ConversationRow {
	result := make([]batch.ConversationRow, 0, len(rows))
	for _, row := range rows {
		if !seen[row] {
			seen[row] = true
			result = append(result, row)
		}
	}
	return result
}

// bindPlan matches the shell's receipt identity and digest rules. It is called
// after all transactional reads so its digest describes the winning snapshot.
func bindPlan(id batch.EffectID, input batch.AssignmentInput, plan batch.AssignmentPlan) (batch.ConversationWriteGroup, error) {
	if now := input.Snapshot.Input.Now; plan.RetryAt.After(now) {
		delay := max(time.Second, plan.RetryAt.Sub(now))
		return batch.ConversationWriteGroup{}, queue.Classify(batch.ErrProjectionConflict, queue.Yield(batch.CausePriorProject, delay))
	}
	group := plan.Group
	receipt := &group.Receipt
	if plan.HoldReason != "" {
		group.Mutations = nil
		receipt.Disposition, receipt.HoldReason = batch.PartHeld, plan.HoldReason
	}
	part := input.Part
	group.ID, receipt.ID = id, id
	receipt.PartIndex, receipt.PartCount = part.Index, part.Count
	receipt.Audio, receipt.CaptureAt, receipt.AudioEnd = part.Audio, part.CaptureAt, part.AudioEnd
	if err := validateDisposition(group); err != nil {
		return batch.ConversationWriteGroup{}, err
	}
	receipt.Digest, receipt.Changed = "", false
	group.ReadSet.Documents = slices.Clone(group.ReadSet.Documents)
	for i := range group.ReadSet.Documents {
		group.ReadSet.Documents[i].Fields = nil
	}
	if receipt.Disposition != batch.PartAssigned {
		receipt.SpeechSeconds = 0
	}
	raw, err := json.Marshal(map[string]any{
		"id": group.ID, "read_set": group.ReadSet, "mutations": group.Mutations, "receipt": group.Receipt,
	})
	if err != nil {
		return batch.ConversationWriteGroup{}, ErrPlan
	}
	sum := sha256.Sum256(raw)
	receipt.Digest = hex.EncodeToString(sum[:])
	return group, nil
}

func validateDisposition(group batch.ConversationWriteGroup) error {
	receipt := group.Receipt
	switch receipt.Disposition {
	case batch.PartAssigned:
		if receipt.ConversationID == "" || len(receipt.Outputs) == 0 ||
			receipt.Outputs[0].ConversationID != receipt.ConversationID {
			return ErrPlan
		}
	case batch.PartEmpty, batch.PartSuperseded, batch.PartDeleted, batch.PartHeld:
		if len(group.Mutations) != 0 || len(receipt.Outputs) != 0 || receipt.ConversationID != "" {
			return ErrPlan
		}
	default:
		return ErrPlan
	}
	return nil
}
