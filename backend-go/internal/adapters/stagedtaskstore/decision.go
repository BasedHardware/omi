package stagedtaskstore

import (
	"context"
	"maps"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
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

func (w *promotionWrite) readDecision(gen int64, id string, selection document) (document, document, taskLinks, error) {
	if gen != w.gen {
		return nil, nil, taskLinks{}, stagedtasks.ErrResolutionGeneration
	}
	raw, err := w.get("candidates", id)
	if err != nil {
		return nil, nil, taskLinks{}, err
	}
	g, _ := storedInt(raw["account_generation"])
	d := candidateDocument(raw, g)
	if d == nil {
		return nil, nil, taskLinks{}, stagedtasks.ErrResolutionMissing
	}
	if d["subject_kind"] == "workstream" && selection != nil {
		return nil, nil, taskLinks{}, stagedtasks.ResolutionConflictError("Summary promotion requires a task-create Candidate")
	}
	prior, err := w.preflight(d)
	return raw, d, prior, err
}

func (w *promotionWrite) preflight(d document) (taskLinks, error) {
	var prior taskLinks
	if d["subject_kind"] == "workstream" {
		return prior, nil
	}
	if d["proposed_action"] != "create" {
		task, err := w.get("action_items", stringField(d, "task_id"))
		if err != nil {
			return prior, err
		}
		if task == nil || rules.Fields(task).Hidden() || rules.Fields(task).Deleted() {
			return prior, stagedtasks.ErrResolutionMissing
		}
		prior = links(task)
	}
	return prior, prior.override(d).check(w.get)
}

func (l taskLinks) check(get func(...string) (document, error)) error {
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
		linked, err := get(key+"s", id)
		if err != nil {
			return err
		}
		if linked == nil {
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
	if err := c.Err(); err != nil {
		return nil, err
	}
	commit, cancel := pg.Cleanup(ctx, 10*time.Second)
	defer cancel()
	var receipt, staged document
	var finish func()
	var release func(context.Context, bool)
	var stream, create bool
	attempt := versionToken()
	err := p.writeCurrent(commit, apix.AccountingCall(commit, c), func(w *promotionWrite) error {
		raw, d, prior, err := w.readDecision(gen, id, selection)
		if err != nil {
			return err
		}
		stream, create = d["subject_kind"] == "workstream", d["proposed_action"] == "create"
		// Preflight and resolution share a snapshot. Open the cache brackets
		// once, only after validation, and hold them across transaction retries.
		if finish == nil {
			finish = p.beginCandidateWrite(commit, w.uid)
			release = p.Items.Begin(commit, w.uid)
		}
		if d["account_generation"] != gen || d["candidate_id"] != id {
			return stagedtasks.ErrResolutionGeneration
		}
		receipt, err = w.decide(id, selection, prior, raw, d)
		if err != nil || p.Sender == nil || receipt["newly_resolved"] != true {
			return err
		}
		staged = receipt
		return w.markReminder(id, stringField(receipt, "task_id"), attempt)
	})
	// A lost reply may exhaust the SDK retries or rerun as a replay.
	if staged != nil && (err != nil || receipt["newly_resolved"] != true) && p.committedReminder(ctx, c, gen, id, attempt) {
		receipt, err = staged, nil
	}
	if finish != nil {
		release(commit, err == nil && (!stream || receipt["newly_resolved"] == true))
		finish()
	}
	if err != nil {
		return nil, err
	}
	taskID := stringField(receipt, "task_id")
	if err = p.afterDecision(ctx, c, gen, id, taskID, create); err != nil {
		return nil, err
	}
	return receipt, nil
}

func (w *promotionWrite) decide(id string, selection document, prior taskLinks, raw, d document) (document, error) {
	var err error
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
