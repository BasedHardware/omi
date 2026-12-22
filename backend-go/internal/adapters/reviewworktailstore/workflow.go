package reviewworktailstore

import (
	"cmp"
	"context"
	"maps"
	"slices"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Workflow resolves durable intents, imports links and projects a thread.
func (s *Store) Workflow(ctx context.Context, c apix.Call, q api.Request) (api.Document, error) {
	result, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		if err := t.control(q); err != nil {
			return nil, err
		}
		if q.Op == api.Detail {
			return t.detail(q.ID)
		}
		if q.Op == api.Import {
			return t.importLinks(q)
		}
		return t.intent(q)
	})
	if err == nil && q.Op == api.Intent {
		err = s.effects.RefreshIndex(ctx, c, str(result["workstream_id"]))
	}
	return result, err
}

func (t *transaction) detail(id string) (doc, error) {
	w := t.get("workstreams", id)
	if w == nil || num(w["account_generation"]) != t.generation {
		return nil, api.Missing("Workflow resource not found")
	}
	w = pick(w, "workstream_id goal_id title objective status current_state_summary next_review_at last_meaningful_progress_at latest_event_sequence created_at updated_at")
	result := doc{"workstream": w}
	tasks := []doc{}
	for _, row := range t.matching("action_items", "workstream_id", id, 0) {
		if row.Fields["workstream_id"] == id && !hidden(row.Fields) && t.current(row.Fields) {
			tasks = append(tasks, taskView(row.Fields))
		}
	}
	result["tasks"] = tasks
	for key, col := range map[string]string{"recent_events": "events", "artifacts": "artifact_refs", "checkpoints": "continuation_checkpoints"} {
		records := []doc{}
		for _, r := range t.scan(col, "workstreams", id) {
			if !t.current(r.Fields) {
				continue
			}
			r.Fields = childView(key, r.Fields)
			records = append(records, r.Fields)
		}
		if key == "recent_events" {
			slices.SortFunc(records, func(a, b doc) int { return cmp.Compare(num(a["sequence"]), num(b["sequence"])) })
			records = records[max(0, len(records)-100):]
		}
		result[key] = records
	}
	return result, nil
}

func (t *transaction) current(d doc) bool {
	return num(d["account_generation"]) == 0 || num(d["account_generation"]) == t.generation
}

func childView(key string, d doc) doc {
	switch key {
	case "recent_events":
		return pick(d, "event_id workstream_id sequence kind summary evidence_refs sensitivity created_at")
	case "artifacts":
		return pick(d, "artifact_id workstream_id status created_at logical_key version supersedes_artifact_id kind uri content_hash source_run_id evidence_event_ids evidence_refs")
	default:
		return pick(d, "runtime_id last_event_sequence context_summary evidence_refs checkpoint_id workstream_id updated_at")
	}
}

func taskView(d doc) doc {
	return pick(d, "id task_id description completed status goal_id workstream_id owner due due_at due_confidence priority recurrence_rule recurrence_parent_id source provenance sort_order indent_level created_at updated_at completed_at reminder_origin creation_receipt")
}

func (t *transaction) newTask(id string, description, goal any, source string) doc {
	return doc{"id": id, "task_id": id, "description": description, "goal_id": goal, "source": source, "status": "active", "owner": "user", "completed": false, "provenance": []any{}, "sort_order": 0, "indent_level": 0, "created_at": t.now, "updated_at": t.now, "account_generation": t.generation}
}

func (t *transaction) thread(id, source string, task, body doc) error {
	existing := t.get("workstreams", id)
	if existing != nil {
		if !t.current(existing) || existing["goal_id"] != task["goal_id"] {
			return api.Conflict("Workflow operation conflicts with current state")
		}
		return nil
	}
	title := cmp.Or(str(body["title"]), str(task["description"]), "Task")
	objective := cmp.Or(str(body["objective"]), str(task["description"]), "Advance this task")
	t.put(doc{"workstream_id": id, "title": string([]rune(title)[:min(256, len([]rune(title)))]), "objective": string([]rune(objective)[:min(2048, len([]rune(objective)))]), "goal_id": task["goal_id"], "account_generation": t.generation, "status": "open", "current_state_summary": "", "latest_event_sequence": 1, "created_at": t.now, "updated_at": t.now}, "workstreams", id)
	event := "wse_" + hash(t.owner + "\x1f" + id + "\x1f" + source)[:32]
	t.put(doc{"event_id": event, "workstream_id": id, "sequence": 1, "kind": "system", "summary": "Work initiated by the user", "evidence_refs": []any{}, "sensitivity": "normal", "created_at": t.now}, "workstreams", id, "events", event)
	return nil
}

func (t *transaction) goal(id any) error {
	if id == nil {
		return nil
	}
	goal := t.get("goals", str(id))
	if goal == nil || !t.current(goal) || goal["status"] == "achieved" || goal["status"] == "abandoned" {
		return api.Conflict("Workflow operation conflicts with current state")
	}
	return nil
}

func (t *transaction) intent(q request) (doc, error) {
	receipt := t.stable("intent", q.Key)
	key := digest(q.Body)
	if saved := t.get("work_intent_receipts", receipt); saved != nil {
		if saved["request_hash"] != key {
			return nil, api.Conflict("Workflow operation conflicts with current state")
		}
		delete(saved, "request_hash")
		return saved, nil
	}
	tid := str(q.Body["task_id"])
	wid := t.stable("workstream", "task\x1f"+tid)
	source := "task:" + tid
	var task doc
	if q.Body["origin"] == "goal" {
		suffix := hash(t.owner + "\x1fgoal-intent\x1f" + receipt)[:32]
		tid, wid = "task_"+suffix, "workstream_"+suffix
		if t.get("action_items", tid) != nil || t.get("workstreams", wid) != nil {
			return nil, api.Conflict("Workflow operation conflicts with current state")
		}
		task = t.newTask(tid, q.Body["anchor_task_description"], q.Body["goal_id"], "work_intent")
		source = "goal:" + str(q.Body["goal_id"]) + ":" + receipt
	} else {
		task = t.get("action_items", tid)
		if hidden(task) {
			return nil, api.Missing("Workflow resource not found")
		}
		if !t.current(task) {
			return nil, api.Conflict("Workflow operation conflicts with current state")
		}
		if linked := str(task["workstream_id"]); linked != "" {
			wid = linked
			if t.get("workstreams", wid) == nil {
				return nil, api.Conflict("Workflow operation conflicts with current state")
			}
		}
	}
	if err := t.goal(task["goal_id"]); err != nil {
		return nil, err
	}
	fresh := t.get("workstreams", wid) == nil
	if err := t.thread(wid, source, task, q.Body); err != nil {
		return nil, err
	}
	task["workstream_id"], task["updated_at"], task["account_generation"] = wid, t.now, t.generation
	t.put(task, "action_items", tid)
	out := doc{"receipt_id": receipt, "workstream_id": wid, "task_id": tid, "goal_id": task["goal_id"], "newly_created": fresh, "created_at": t.now}
	saved := maps.Clone(out)
	saved["request_hash"] = key
	t.put(saved, "work_intent_receipts", receipt)
	return out, nil
}

func (t *transaction) importLinks(q request) (doc, error) {
	id := t.stable("links", q.Key)
	key := digest(q.Body)
	if saved := t.get("workflow_mutation_receipts", id); saved != nil {
		if saved["request_hash"] != key {
			return nil, api.Conflict("Workflow operation conflicts with current state")
		}
		return obj(saved["result"]), nil
	}
	report := doc{"imported": 0, "unchanged": 0, "failed": 0}
	failed := []string{}
	for _, v := range array(q.Body["links"]) {
		link := obj(v)
		tid := str(link["task_id"])
		outcome := t.link(tid, str(link["goal_id"]))
		report[outcome] = num(report[outcome]) + 1
		if outcome == "failed" {
			failed = append(failed, tid)
		}
	}
	report["failure_task_ids"] = failed
	t.put(doc{"result": report, "request_hash": key, "status": "completed", "created_at": t.now}, "workflow_mutation_receipts", id)
	return report, nil
}

func (t *transaction) link(id, goal string) string {
	task := t.get("action_items", id)
	g := t.get("goals", goal)
	if hidden(task) || g == nil || num(g["account_generation"]) != t.generation || !t.current(task) {
		return "failed"
	}
	if wid := str(task["workstream_id"]); wid != "" {
		w := t.get("workstreams", wid)
		if w["goal_id"] != goal || num(w["account_generation"]) != t.generation {
			return "failed"
		}
	}
	outcome := "imported"
	if task["goal_id"] == goal {
		outcome = "unchanged"
	} else if task["goal_id"] != nil {
		return "failed"
	}
	task["goal_id"], task["updated_at"], task["account_generation"] = goal, t.now, t.generation
	t.put(task, "action_items", id)
	return outcome
}
