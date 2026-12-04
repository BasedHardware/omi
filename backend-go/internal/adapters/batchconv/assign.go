package batchconv

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.AtomicProjectionAssignment = Store{}

// AssignPart is the read-budget-preserving projection entry point. Discovery,
// incremental point reads, planning and application share one attempt. The
// split ports can validate a detached plan but must re-read its witnesses.
func (s Store) AssignPart(ctx context.Context, g queue.Guarded, input batch.AssignmentInput, assign batch.ProjectionAssignment) (batch.AssignmentReceipt, error) {
	id := batch.EffectID{
		Authority: input.Snapshot.Authority, SegmentID: input.Snapshot.Unit.Key.SegmentID, PartID: input.Part.ID,
	}
	id.Authority.ConversationIDs = append(append([]string{}, id.Authority.ConversationIDs...), input.Part.PrivacyConversationIDs...)
	return s.apply(ctx, g, id, "", func(r *Reader) (batch.ConversationWriteGroup, error) {
		return r.planPart(input, assign)
	})
}

func (r *Reader) planPart(input batch.AssignmentInput, assign batch.ProjectionAssignment) (batch.ConversationWriteGroup, error) {
	if assign == nil {
		return batch.ConversationWriteGroup{}, ErrPlan
	}
	filter, err := selection(batch.CandidateQuery{
		Authority: input.Snapshot.Authority, Unit: input.Snapshot.Unit, Part: input.Part, Policy: input.Policy,
	})
	if err != nil {
		return batch.ConversationWriteGroup{}, err
	}
	input.ReadSet, err = r.discover(filter)
	if err != nil {
		return batch.ConversationWriteGroup{}, err
	}
	seen := make(map[batch.ConversationRow]bool)
	for {
		plan, err := assign(input)
		if err != nil {
			return batch.ConversationWriteGroup{}, err
		}
		if len(plan.PointReads) == 0 {
			return plan.Group, nil
		}
		need := unseen(plan.PointReads, seen)
		if len(need) == 0 || len(seen) > 1024 {
			return batch.ConversationWriteGroup{}, ErrPlan
		}
		points, err := r.points(need)
		if err != nil {
			return batch.ConversationWriteGroup{}, err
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
