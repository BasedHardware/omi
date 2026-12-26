package stagedtaskstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// RejectPending mirrors feedback replay after the override has committed.
func (p Promoter) RejectPending(ctx context.Context, call apix.Call, id, reason string, gen int64) error {
	var pending bool
	err := New(p.docs).read(ctx, call, func(tx docstore.TenantReadTx, _ int64) error {
		var row document
		if _, e := tx.Get([]string{"candidates", id}, &row); e != nil {
			return e
		}
		pending = candidateDocument(row, gen)["status"] == "pending"
		return nil
	})
	if err != nil || !pending {
		return err
	}
	_, err = p.Resolve(ctx, call, stagedtasks.Resolution{CandidateID: id, Generation: gen, Status: stagedtasks.Rejected, Reason: reason})
	return err
}

// CompleteTask proposes completion. Only a later acceptance changes the task.
func (p Promoter) CompleteTask(ctx context.Context, call apix.Call, id, feedbackID string, gen int64) (string, error) {
	row, err := p.CreateCandidate(ctx, call, gen, "already-handled:"+feedbackID, stagedtasks.Document{
		"subject_kind": "task", "proposed_action": "complete", "task_id": id, "task_change": document{"status": "completed"},
		"capture_confidence": 1.0, "ownership_confidence": 1.0, "source_surface": "feedback",
		"evidence_refs": []any{document{"kind": "external", "scope": "canonical", "id": feedbackID}},
	})
	return stringField(row, "candidate_id"), err
}
