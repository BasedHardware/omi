package batchfollow

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Coordination is the authoritative projection and deletion store.
type Coordination interface {
	LoadProjection(context.Context, queue.Guarded, batch.UnitKey) (batch.ProjectionSnapshot, error)
	LoadCompletion(context.Context, queue.Guarded, batch.Owner, string, int64) (batch.CompletionSnapshot, error)
	SuppressFollowup(context.Context, queue.Guarded, batch.UnitKey, int) error
}

// Runtime joins persisted coordination with the assignment and follow-up receipts.
type Runtime struct {
	Coordination
	Store Store
}

// Wire registers the follow-up handler for the declared kind and binds the
// ordered projection worker to its asynchronous continuation and completion read.
func (r Runtime) Wire(project batch.ProjectWorker) (batch.ProjectWorker, batch.Followup) {
	project.FollowupJob = batch.NewFollowupJob
	project.Completion.Inputs = r
	return project, batch.Followup{Source: r, Assignment: r.Store, Playback: r.Store, Enrichment: r.Store}
}

// LoadFollowup returns the Firestore part under current authority, preserving
// the cursor continuation even when the subject can no longer be disclosed.
func (r Runtime) LoadFollowup(ctx context.Context, g queue.Guarded, key batch.UnitKey, index int) (batch.FollowupPart, error) {
	snapshot, err := r.LoadProjection(ctx, g, key)
	if errors.Is(err, queue.ErrAbsent) || errors.Is(err, queue.ErrErased) {
		return batch.FollowupPart{}, batch.ErrFollowupGone
	}
	if err != nil {
		return batch.FollowupPart{}, err
	}
	if snapshot.Input.State == rules.ProjectionFenced {
		return batch.FollowupPart{}, batch.ErrFollowupGone
	}
	return r.part(ctx, g, snapshot, index)
}

func (r Runtime) part(ctx context.Context, g queue.Guarded, snapshot batch.ProjectionSnapshot, index int) (batch.FollowupPart, error) {
	part, err := r.Store.LoadPart(ctx, g, snapshot, index)
	if errors.Is(err, batch.ErrFollowupGone) {
		part.More = index+1 < len(snapshot.Input.AppliedParts)
	}
	return part, err
}

// FinishFollowup has no successor because the ordered completion job was
// enqueued atomically with the first follow-up and rechecks durable readiness.
func (Runtime) FinishFollowup(context.Context, queue.Guarded, batch.UnitKey) ([]queue.NewJob, error) {
	return nil, nil
}

// LoadCompletion overlays canonical and deletion dispositions on the immutable
// part set. A suppressed part stays deleted even if authority later recovers.
func (r Runtime) LoadCompletion(ctx context.Context, g queue.Guarded, owner batch.Owner, uploadID string, sequence int64) (batch.CompletionSnapshot, error) {
	snapshot, err := r.Coordination.LoadCompletion(ctx, g, owner, uploadID, sequence)
	if err != nil || !snapshot.Poll.GenerationMatches {
		return snapshot, err
	}
	for i := range snapshot.Settlement.Siblings {
		sibling := &snapshot.Settlement.Siblings[i]
		if sibling.Projected != rules.ProjectionProjected || sibling.Erased {
			continue
		}
		unit := snapshot.Settlement.Upload.Units[i]
		authority := snapshot.Authority
		authority.ConversationIDs = append([]string{unit.TargetConversationID, unit.CaptureSourceID,
			snapshot.Settlement.Upload.ConversationID}, unit.SourceConversationIDs...)
		authority.ConversationIDs = uniqueNonempty(authority.ConversationIDs)
		projected := batch.ProjectionSnapshot{Unit: unit, Upload: snapshot.Settlement.Upload, Authority: authority,
			Input: rules.ProjectionInput{AppliedParts: sibling.Parts}}
		for j := range sibling.Receipts {
			receipt := &sibling.Receipts[j]
			if receipt.Disposition == rules.PartSourceDeleted {
				continue
			}
			var ready bool
			*receipt, ready, err = r.completionPart(ctx, g, projected, j)
			if errors.Is(err, batch.ErrFollowupGone) {
				if err = r.SuppressFollowup(ctx, g, unit.Key, j); err != nil {
					return snapshot, err
				}
				*receipt = rules.CompletionPart{Disposition: rules.PartSourceDeleted}
				ready = true
			}
			if err != nil {
				return snapshot, err
			}
			snapshot.AwaitingFollowup = snapshot.AwaitingFollowup || !ready
			sibling.Ready = sibling.Ready && ready
		}
	}
	return snapshot, nil
}

func uniqueNonempty(ids []string) []string {
	out := make([]string, 0, len(ids))
	for _, id := range ids {
		if id != "" {
			out = append(out, id)
		}
	}
	return unique(out)
}

func (r Runtime) completionPart(ctx context.Context, g queue.Guarded, s batch.ProjectionSnapshot, index int) (rules.CompletionPart, bool, error) {
	var result rules.CompletionPart
	part, err := r.part(ctx, g, s, index)
	if err != nil {
		return result, false, err
	}
	switch part.Disposition {
	case batch.PartEmpty:
		return result, true, nil
	case batch.PartSuperseded:
		result.Disposition = rules.PartSuperseded
		return result, true, nil
	case batch.PartDeleted:
		result.Disposition = rules.PartSourceDeleted
		return result, true, nil
	case batch.PartHeld:
		return result, false, nil
	case batch.PartAssigned:
	default:
		return result, false, batch.ErrProjectionInvariant
	}
	ids, ready, err := r.Store.ReadReady(ctx, g, part)
	if err != nil || !ready {
		return result, false, err
	}
	for _, id := range ids {
		output := rules.VisibleOutput{ConversationID: id}
		for _, policy := range part.OutputPolicies {
			if policy.ConversationID == id {
				output.Created = policy.Created
				break
			}
		}
		result.Outputs = append(result.Outputs, output)
	}
	return result, true, nil
}

var _ batch.FollowupSource = Runtime{}
var _ batch.CompletionInputs = Runtime{}
