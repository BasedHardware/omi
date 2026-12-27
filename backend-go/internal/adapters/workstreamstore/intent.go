package workstreamstore

import (
	"cmp"
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Intents holds the action-item cache fence across the entire receipt transaction.
type Intents struct {
	*Store
	Index *AssociationIndex
	Items interface {
		Begin(context.Context, string) func(context.Context, bool)
	}
}

type intentReceipt struct {
	workstreams.IntentReceipt
	Hash string `firestore:"request_hash"`
}

// ResolveIntent replays a matching receipt or atomically links the source and initial event.
func (s Intents) ResolveIntent(ctx context.Context, call apix.Call, in workstreams.Intent) (workstreams.IntentReceipt, error) {
	owner := call.Tenant()
	gen := strconv.FormatInt(in.Generation, 10)
	id := stableDocumentID("intent", owner, gen, in.Key)
	ref, err := docstore.Doc("users", owner, "work_intent_receipts", id)
	if err != nil {
		return workstreams.IntentReceipt{}, err
	}
	fields := map[string]any{"title": in.Title, "objective": in.Objective}
	if in.TaskID != "" {
		fields["origin"], fields["task_id"] = "task", in.TaskID
	} else {
		fields["origin"], fields["goal_id"], fields["anchor_task_description"] = "goal", in.GoalID, in.Anchor
	}
	hash, err := mutationHash(fields)
	if err != nil {
		return workstreams.IntentReceipt{}, err
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	var result workstreams.IntentReceipt
	changed := false
	var stream workstreams.Workstream
	release := s.Items.Begin(ctx, owner)
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		changed = false
		stream = workstreams.Workstream{}
		if e := checkGeneration(tx, owner, in.Generation); e != nil {
			return e
		}
		var prior intentReceipt
		found, e := tx.Get(ref, &prior)
		if e != nil {
			return e
		}
		if found {
			if prior.Hash != hash {
				return workstreams.ErrWorkflowConflict
			}
			result = prior.IntentReceipt
			return nil
		}
		result = workstreams.IntentReceipt{ID: id, At: now, TaskID: in.TaskID}
		w := intentWrite{tx: tx, owner: owner, in: in, out: &result}
		if in.TaskID == "" {
			changed, e = true, w.fromGoal()
		} else {
			changed, e = w.fromTask(gen)
		}
		if e != nil {
			return e
		}
		stream = w.stream
		return tx.Create(ref, intentReceipt{result, hash})
	})
	release(ctx, err == nil && changed)
	if err == nil {
		// A derived index failure never changes the committed receipt.
		s.refreshIndex(ctx, call, result.StreamID, in.Generation, stream)
	}
	return result, err
}

type intentWrite struct {
	stream     workstreams.Workstream
	legacyGoal *docstore.Ref
	tx         *docstore.Tx
	owner      string
	in         workstreams.Intent
	out        *workstreams.IntentReceipt
}

func (w *intentWrite) read(collection, id string) (docstore.Ref, map[string]any, error) {
	ref, err := docstore.Doc("users", w.owner, collection, id)
	if err != nil {
		return ref, nil, err
	}
	var d map[string]any
	_, err = w.tx.Get(ref, &d)
	return ref, d, err
}

func intentGeneration(row map[string]any) int64 {
	if row["account_generation"] == nil {
		return 0
	}
	if gen, ok := row["account_generation"].(int64); ok {
		return gen
	}
	return -1
}

func (w *intentWrite) checkGoal(id string, legacy bool) error {
	ref, row, err := w.read("goals", id)
	if err != nil {
		return err
	}
	gen := intentGeneration(row)
	ended := row["status"] == "achieved" || row["status"] == "abandoned" || row["status"] == nil && row["is_active"] == false
	if row == nil || ended || gen != w.in.Generation && (!legacy || gen != 0) {
		return workstreams.ErrWorkflowConflict
	}
	w.out.GoalID = &id
	if legacy && gen == 0 {
		w.legacyGoal = &ref
	}
	return nil
}

func (w *intentWrite) fromTask(gen string) (bool, error) {
	taskRef, task, err := w.read("action_items", w.in.TaskID)
	if err != nil {
		return false, err
	}
	if task == nil {
		return false, workstreams.ErrWorkflowMissing
	}
	generation := intentGeneration(task)
	if generation != 0 && generation != w.in.Generation {
		return false, workstreams.ErrWorkflowConflict
	}
	if goal, ok := task["goal_id"].(string); ok && goal != "" {
		if err = w.checkGoal(goal, true); err != nil {
			return false, err
		}
	}
	linked, ok := task["workstream_id"].(string)
	if !ok {
		linked = ""
	}
	w.out.StreamID = cmp.Or(linked, stableDocumentID("workstream", w.owner, gen, "task", w.in.TaskID))
	ref, row, err := w.read(workstreamCollection, w.out.StreamID)
	if err != nil {
		return false, err
	}
	return w.linkTask(taskRef, ref, task, row, linked != "", generation)
}

func (w *intentWrite) linkTask(taskRef, ref docstore.Ref, task, row map[string]any, linked bool, generation int64) (bool, error) {
	if err := w.validateLink(task, row, linked); err != nil {
		return false, err
	}
	var err error
	patch := map[string]any{"account_generation": w.in.Generation, "updated_at": w.out.At}
	if w.legacyGoal != nil {
		if err = w.tx.Update(*w.legacyGoal, patch); err != nil {
			return false, err
		}
	}
	if linked {
		if generation == 0 {
			if err = w.tx.Update(taskRef, patch); err != nil {
				return false, err
			}
		}
		if intentGeneration(row) == 0 {
			err = w.tx.Update(ref, patch)
		}
		return generation == 0, err
	}
	if row == nil {
		description, ok := task["description"].(string)
		if !ok {
			description = ""
		}
		if err = w.createStream(ref, description, "task:"+w.in.TaskID, "Work initiated by the user"); err != nil {
			return false, err
		}
	}
	return true, w.tx.Update(taskRef, map[string]any{"workstream_id": w.out.StreamID, "account_generation": w.in.Generation, "updated_at": w.out.At})
}

func (w *intentWrite) fromGoal() error {
	if err := w.checkGoal(w.in.GoalID, false); err != nil {
		return err
	}
	r := w.out
	r.StreamID = stableDocumentID("workstream", w.owner, "goal-intent", r.ID)
	r.TaskID = stableDocumentID("task", w.owner, "goal-intent", r.ID)
	stream, row, err := w.read(workstreamCollection, r.StreamID)
	if err != nil {
		return err
	}
	if row != nil {
		return workstreams.ErrWorkflowConflict
	}
	task, row, err := w.read("action_items", r.TaskID)
	if err != nil {
		return err
	}
	if row != nil {
		return workstreams.ErrWorkflowConflict
	}
	if err = w.createStream(stream, "", "goal:"+w.in.GoalID+":"+r.ID, "Work initiated from a goal by the user"); err != nil {
		return err
	}
	return w.tx.Create(task, map[string]any{
		"id": r.TaskID, "task_id": r.TaskID, "description": w.in.Anchor, "status": "active", "completed": false,
		"goal_id": w.in.GoalID, "workstream_id": r.StreamID, "owner": "user", "due_at": nil, "due_confidence": nil,
		"priority": nil, "recurrence_rule": nil, "recurrence_parent_id": nil, "source": "explicit_goal_intent",
		"provenance": []any{}, "sort_order": 0, "indent_level": 0, "created_at": r.At, "updated_at": r.At, "account_generation": w.in.Generation,
	})
}

func (w *intentWrite) createStream(ref docstore.Ref, desc, key, summary string) error {
	r := w.out
	id := stableDocumentID("wse", w.owner, r.StreamID, key)
	event, err := docstore.Doc("users", w.owner, workstreamCollection, r.StreamID, "events", id)
	if err != nil {
		return err
	}
	title, objective := "", ""
	if w.in.Title != nil {
		title = *w.in.Title
	}
	if w.in.Objective != nil {
		objective = *w.in.Objective
	}
	fields := map[string]any{
		"workstream_id": r.StreamID, "title": cmp.Or(title, desc, "Task"), "objective": cmp.Or(objective, desc, "Advance this task"),
		"status": "open", "current_state_summary": "", "last_meaningful_progress_at": r.At, "latest_event_sequence": 1,
		"created_at": r.At, "updated_at": r.At, "account_generation": w.in.Generation,
	}
	if r.GoalID != nil {
		fields["goal_id"] = *r.GoalID
	}
	if w.stream, err = decodeWorkstream(fields); err != nil {
		return err
	}
	if err = w.tx.Create(ref, fields); err != nil {
		return err
	}
	r.Created = true
	return w.tx.Create(event, map[string]any{"event_id": id, "workstream_id": r.StreamID, "sequence": 1, "kind": "system", "summary": summary, "evidence_refs": []any{}, "sensitivity": "normal", "created_at": r.At})
}

func (w *intentWrite) validateLink(task, row map[string]any, linked bool) error {
	gen := intentGeneration(row)
	if linked && (row == nil || gen != 0 && gen != w.in.Generation) {
		return workstreams.ErrWorkflowConflict
	}
	if row != nil {
		stream, err := decodeWorkstream(row)
		if err != nil {
			return err
		}
		if gen == w.in.Generation || linked && gen == 0 {
			w.stream = stream
		}
		if row["goal_id"] != task["goal_id"] {
			return workstreams.ErrWorkflowConflict
		}
	}
	return nil
}
