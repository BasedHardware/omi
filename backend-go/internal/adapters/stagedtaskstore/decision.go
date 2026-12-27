package stagedtaskstore

import (
	"context"
	"maps"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type taskLinks struct{ goal, stream any }

func links(row document) taskLinks { return taskLinks{row["goal_id"], row["workstream_id"]} }
func (l taskLinks) override(d document) taskLinks {
	if d["goal_id"] != nil {
		l.goal = d["goal_id"]
	}
	if d["workstream_id"] != nil {
		l.stream = d["workstream_id"]
	}
	return l
}

func (p Promoter) preflight(ctx context.Context, c apix.Call, gen int64, id string) (document, taskLinks, error) {
	var d document
	var prior taskLinks
	err := New(p.docs).read(ctx, c, func(tx docstore.TenantReadTx, current int64) error {
		if current != gen {
			return stagedtasks.ErrResolutionGeneration
		}
		var raw document
		if _, err := tx.Get([]string{"candidates", id}, &raw); err != nil {
			return err
		}
		g, _ := storedInt(raw["account_generation"])
		d = candidateDocument(raw, g)
		if d == nil {
			return stagedtasks.ErrResolutionMissing
		}
		if d["subject_kind"] == "workstream" {
			return nil
		}
		if d["proposed_action"] != "create" {
			var task document
			found, err := tx.Get([]string{"action_items", stringField(d, "task_id")}, &task)
			if err != nil {
				return err
			}
			if !found || rules.Fields(task).Hidden() || rules.Fields(task).Deleted() {
				return stagedtasks.ErrResolutionMissing
			}
			prior = links(task)
		}
		return prior.override(d).check(tx)
	})
	return d, prior, err
}

func (l taskLinks) check(tx docstore.TenantReadTx) error {
	for _, key := range []string{"goal", "workstream"} {
		v := l.goal
		if key == "workstream" {
			v = l.stream
		}
		if v == nil {
			continue
		}
		id, ok := v.(string)
		if !ok {
			return stagedtasks.ResolutionConflictError(key + " does not exist")
		}
		var linked document
		found, err := tx.Get([]string{key + "s", id}, &linked)
		if err != nil {
			return err
		}
		if !found {
			return stagedtasks.ResolutionConflictError(key + " does not exist")
		}
		if key == "workstream" && linked["goal_id"] != l.goal {
			return stagedtasks.ResolutionConflictError("task goal_id must match workstream goal_id")
		}
	}
	return nil
}

// AcceptCandidate resolves one explicit gesture. The summary link, if supplied,
// shares the task and Candidate transaction, including on receipt replays.
func (p Promoter) AcceptCandidate(ctx context.Context, c apix.Call, gen int64, id string, selection stagedtasks.Document) (stagedtasks.Document, error) {
	d, prior, err := p.preflight(ctx, c, gen, id)
	if err != nil {
		return nil, err
	}
	stream := d["subject_kind"] == "workstream"
	if stream && selection != nil {
		return nil, stagedtasks.ResolutionConflictError("Summary promotion requires a task-create Candidate")
	}
	var receipt document
	finish := p.beginCandidateWrite(ctx, c.Tenant())
	release := p.Items.Begin(ctx, c.Tenant())
	err = p.write(ctx, c, gen, func(w *promotionWrite) error {
		var e error
		receipt, e = w.decide(id, selection, prior)
		return e
	})
	release(ctx, err == nil && (!stream || receipt["newly_resolved"] == true))
	finish()
	if err != nil {
		return nil, err
	}
	fresh := receipt["newly_resolved"] == true
	if stream && fresh && p.RefreshIndex != nil {
		p.RefreshIndex(ctx, c, stringField(receipt, "workstream_id"), gen)
	}
	if d["proposed_action"] == "create" {
		if err = p.finishLocal(ctx, c, gen, id); err != nil {
			return nil, err
		}
	}
	if err = p.sendReminder(ctx, c, stringField(receipt, "task_id"), fresh); err != nil {
		return nil, err
	}
	return receipt, nil
}

func (w *promotionWrite) decide(id string, selection document, prior taskLinks) (document, error) {
	raw, err := w.get("candidates", id)
	if err != nil {
		return nil, err
	}
	if raw == nil {
		return nil, stagedtasks.ErrResolutionMissing
	}
	d := candidateDocument(raw, w.gen)
	if d == nil || d["candidate_id"] != id {
		return nil, stagedtasks.ErrResolutionGeneration
	}
	var summary *summaryLink
	if selection != nil {
		summary, err = w.readSelection(selection, d)
		if err != nil {
			return nil, err
		}
	}
	fresh := d["status"] != "accepted"
	if fresh {
		if err = w.applyDecision(raw, d, summary, prior); err != nil {
			return nil, err
		}
	} else if summary != nil {
		if err = summary.replay(w, stringField(d, "result_task_id")); err != nil {
			return nil, err
		}
	}
	return document{"candidate_id": id, "receipt_id": stable("receipt", id, strconv.FormatInt(w.gen, 10), "accepted"), "status": "accepted", "task_id": raw["result_task_id"], "workstream_id": raw["result_workstream_id"], "newly_resolved": fresh, "resolved_at": raw["resolved_at"], "creation_receipt": nil}, nil
}

func (w *promotionWrite) applyDecision(raw, d document, summary *summaryLink, prior taskLinks) error {
	if d["status"] != "pending" {
		return stagedtasks.ResolutionConflictError("Candidate already " + stringField(d, "status"))
	}
	if expired(d, w.now) {
		return stagedtasks.ResolutionConflictError("Candidate suggestion has expired")
	}
	if d["subject_kind"] == "workstream" {
		return w.acceptStream(raw, d)
	}
	id := stringField(d, "candidate_id")
	claim, err := w.get("candidate_resolution_claims", id)
	if err != nil {
		return err
	}
	if claimBlocksResolution(claim, w.now) {
		return stagedtasks.ResolutionConflictError("Candidate resolution is already claimed")
	}
	if d["proposed_action"] == "create" {
		if err = w.validateLinks(d); err != nil {
			return err
		}
		_, err = w.createAcceptedTask(raw, d, summary)
		return err
	}
	return w.modifyTask(raw, d, prior)
}

func (w *promotionWrite) modifyTask(raw, d document, prior taskLinks) error {
	id := stringField(d, "task_id")
	task, err := w.get("action_items", id)
	if err != nil {
		return err
	}
	if task == nil || rules.Fields(task).Deleted() {
		return stagedtasks.ErrResolutionMissing
	}
	if gen, ok := storedInt(task["account_generation"]); ok && gen != 0 && gen != w.gen {
		return stagedtasks.ErrResolutionGeneration
	}
	if rules.Fields(task).Locked() {
		return stagedtasks.ResolutionConflictError("Action item is locked")
	}
	if links(task) != prior {
		return stagedtasks.ResolutionConflictError("task links changed while resolving Candidate")
	}
	final := prior.override(d)
	conflict := errEndedTaskGoal
	if final == prior {
		conflict = ""
	}
	if err = w.validateTaskLinks(final, conflict); err != nil {
		return err
	}
	change := object(d["task_change"])
	for key := range object(raw["task_change"]) {
		task[key] = change[key]
	}
	if due := object(change["due"]); due != nil {
		task["due_at"] = due["instant"]
	} else if _, set := object(raw["task_change"])["due_at"]; set {
		task["due"] = nil
	}
	for _, key := range []string{"goal_id", "workstream_id"} {
		if d[key] != nil {
			task[key] = d[key]
		}
	}
	task["provenance"] = combine(task["provenance"], d["evidence_refs"], true)
	if status := change["status"]; status != nil {
		task["completed"] = status == "completed"
		task["completed_at"] = nil
		if status == "completed" {
			task["completed_at"] = w.now
		}
	}
	task["account_generation"], task["updated_at"] = w.gen, w.now
	if err = w.set("action_items", id, task); err != nil {
		return err
	}
	maps.Copy(raw, document{"status": "accepted", "resolution_reason": "accepted", "result_task_id": id, "resolved_at": w.now, "expires_at": nil})
	return w.set("candidates", stringField(d, "candidate_id"), raw)
}

// A workstream proposal creates an anchor task and a system journal entry.
func (w *promotionWrite) acceptStream(raw, d document) error {
	id := stringField(d, "candidate_id")
	streamID, taskID := w.id("workstream", id), w.id("task", id)
	if err := w.validateTaskLinks(taskLinks{goal: d["goal_id"]}, "ended goal cannot receive new work"); err != nil {
		return err
	}
	stream, err := w.get("workstreams", streamID)
	if err != nil {
		return err
	}
	task, err := w.get("action_items", taskID)
	if err != nil {
		return err
	}
	if stream != nil || task != nil {
		return stagedtasks.ResolutionConflictError("deterministic workstream resolution id collision")
	}
	proposal := object(d["workstream_proposal"])
	eventID := stable("wse", w.uid, streamID, id)
	stream = document{
		"workstream_id": streamID, "title": proposal["title"], "objective": proposal["objective"],
		"current_state_summary": proposal["objective"], "status": "open", "latest_event_sequence": 1,
		"last_meaningful_progress_at": w.now, "created_at": w.now, "updated_at": w.now, "account_generation": w.gen,
	}
	if d["goal_id"] != nil {
		stream["goal_id"] = d["goal_id"]
	}
	if err = w.set("workstreams", streamID, stream); err != nil {
		return err
	}
	event, err := docstore.Doc("users", w.uid, "workstreams", streamID, "events", eventID)
	if err != nil {
		return err
	}
	if err = w.tx.Create(event, document{"event_id": eventID, "workstream_id": streamID, "sequence": 1, "kind": "system", "summary": "Work initiated from an accepted suggestion", "sensitivity": "normal", "evidence_refs": d["evidence_refs"], "created_at": w.now}); err != nil {
		return err
	}
	task = maps.Clone(object(proposal["anchor_task"]))
	delete(task, "due")
	maps.Copy(task, document{"id": taskID, "task_id": taskID, "goal_id": d["goal_id"], "workstream_id": streamID, "status": "active", "completed": false, "source": d["source_surface"], "provenance": d["evidence_refs"], "sort_order": 0, "indent_level": 0, "created_at": w.now, "updated_at": w.now, "account_generation": w.gen})
	if err = w.set("action_items", taskID, task); err != nil {
		return err
	}
	maps.Copy(raw, document{"status": "accepted", "resolution_reason": "accepted", "result_task_id": taskID, "result_workstream_id": streamID, "resolved_at": w.now})
	if err = w.set("candidates", id, raw); err != nil {
		return err
	}
	queue, err := docstore.Doc("users", w.uid, outbox, id)
	if err != nil {
		return err
	}
	return w.tx.Create(queue, w.dispatchRow(id, taskID))
}
