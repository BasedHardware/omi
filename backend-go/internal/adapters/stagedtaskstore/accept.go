package stagedtaskstore

import (
	"context"
	"errors"
	"maps"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type promotionWrite struct {
	reminder bool
	tx       *docstore.Tx
	uid      string
	gen      int64
	now      time.Time
}

func (w *promotionWrite) id(prefix, key string) string {
	return stable(prefix, w.uid, strconv.FormatInt(w.gen, 10), key)
}

func (w *promotionWrite) get(parts ...string) (document, error) {
	ref, err := docstore.Doc("users", w.uid, parts...)
	if err != nil {
		return nil, err
	}
	var d document
	_, err = w.tx.Get(ref, &d)
	return d, err
}

func (w *promotionWrite) set(collection, id string, d document) error {
	ref, err := docstore.Doc("users", w.uid, collection, id)
	if err != nil {
		return err
	}
	return w.tx.Set(ref, d)
}

func (p Promoter) write(ctx context.Context, c apix.Call, gen int64, fn func(*promotionWrite) error) error {
	return p.writeCurrent(ctx, c, func(w *promotionWrite) error {
		if w.gen != gen {
			return failure(409, "Task account generation changed")
		}
		return fn(w)
	})
}

func (p Promoter) writeCurrent(ctx context.Context, c apix.Call, fn func(*promotionWrite) error) error {
	uid := c.Tenant()
	control, err := docstore.Doc("users", uid, controlCollection, "state")
	if err != nil {
		return err
	}
	return p.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		state, e := readWorkflowControl(tx, control)
		if e != nil {
			return e
		}
		return fn(&promotionWrite{tx: tx, uid: uid, gen: state.generation, now: p.clock.Now().UTC().Truncate(time.Microsecond)})
	})
}

const outbox = "candidate_integration_outbox"

func (p Promoter) accept(ctx context.Context, c apix.Call, gen int64, candidate document) (string, error) {
	id := stringField(candidate, "candidate_id")
	taskID := stringField(candidate, "result_task_id")
	if candidate["status"] == "pending" {
		if err := p.checkLinks(ctx, c, candidate); err != nil {
			return "", err
		}
		if err := c.Err(); err != nil {
			return "", err
		}
		commit, cancel := pg.Cleanup(ctx, 10*time.Second)
		defer cancel()
		finish := p.beginCandidateWrite(commit, c.Tenant())
		release := p.Items.Begin(commit, c.Tenant())
		attempt := versionToken()
		var staged string
		err := p.write(commit, apix.AccountingCall(commit, c), gen, func(w *promotionWrite) error {
			var e error
			taskID, e = w.resolve(id)
			if e != nil || !w.reminder || p.Sender == nil {
				return e
			}
			staged = taskID
			return w.markReminder(id, taskID, attempt)
		})
		if err != nil && staged != "" && p.committedReminder(ctx, c, gen, id, attempt) {
			taskID, err = staged, nil
		}
		release(commit, err == nil)
		finish()
		if err != nil {
			return "", err
		}
		if err = p.afterDecision(ctx, c, gen, id, taskID, true); err != nil {
			return "", err
		}
	}
	if taskID == "" {
		return "", failure(409, "Accepted staged Candidate has no task")
	}
	return taskID, nil
}

func (p Promoter) readPromoted(ctx context.Context, c apix.Call, taskID, id string) (document, error) {
	var task document
	err := p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		found, e := tx.Get([]string{"action_items", taskID}, &task)
		if e == nil && (!found || rules.Fields(task).Hidden() || rules.Fields(task).Deleted()) {
			task = document{"id": taskID, "candidate_id": id}
		} else if e == nil {
			task = promotedTask(taskID, task)
		}
		return e
	})
	return task, err
}

func (w *promotionWrite) resolve(id string) (string, error) {
	raw, err := w.get("candidates", id)
	if err != nil {
		return "", err
	}
	if raw == nil {
		return "", failure(404, "Staged task not found or already promoted")
	}
	d := candidateDocument(raw, w.gen)
	conflict := failure(409, "Staged task Candidate cannot be promoted")
	if !stagedtasks.Compatible(d) || d["candidate_id"] != id {
		return "", conflict
	}
	if d["status"] == "accepted" {
		return stringField(d, "result_task_id"), nil
	}
	claim, err := w.get("candidate_resolution_claims", id)
	if err != nil {
		return "", err
	}
	if d["status"] != "pending" || expired(d, w.now) || claimBlocksResolution(claim, w.now) {
		return "", conflict
	}
	if err = w.validateLinks(d); err != nil {
		if _, ok := errors.AsType[stagedtasks.ResolutionConflictError](err); ok {
			return "", conflict
		}
		return "", err
	}
	taskID, err := w.createAcceptedTask(raw, d, nil)
	if _, ok := errors.AsType[stagedtasks.ResolutionConflictError](err); ok {
		return "", conflict
	}
	return taskID, err
}

func (w *promotionWrite) createAcceptedTask(raw, d document, summary *summaryLink) (string, error) {
	id := stringField(d, "candidate_id")
	taskID := w.id("task", id)
	existing, err := w.get("action_items", taskID)
	if err != nil {
		return "", err
	}
	if existing != nil && existing["candidate_id"] != id {
		return "", stagedtasks.ResolutionConflictError("deterministic task id collision")
	}
	queue := w.dispatchRow(id, taskID)
	task := existing
	if task == nil {
		task = w.task(taskID, d)
		if summary != nil {
			task["conversation_id"] = summary.conversation
		}
	}
	if origin := object(d["reminder_origin"]); origin != nil {
		receipt := w.creationReceipt(taskID, d)
		task["creation_receipt"] = receipt
		raw["creation_receipt"] = receipt
		queue["policy_revision"] = origin["policy_revision"]
	}
	if existing == nil || d["reminder_origin"] != nil {
		if err = w.set("action_items", taskID, task); err != nil {
			return "", err
		}
	}
	if summary != nil {
		if err = summary.link(w, taskID); err != nil {
			return "", err
		}
	}
	maps.Copy(raw, document{"status": "accepted", "resolution_reason": "accepted", "result_task_id": taskID, "resolved_at": w.now, "expires_at": nil})
	if err = w.set("candidates", id, raw); err != nil {
		return "", err
	}
	w.reminder = true
	return taskID, w.set(outbox, id, queue)
}

func (w *promotionWrite) task(id string, d document) document {
	result := compact(object(d["task_change"]))
	if origin := object(d["reminder_origin"]); origin != nil {
		result["reminder_origin"] = origin
		result["conversation_id"] = nil
		if origin["review_reason"] == "owner_unresolved" {
			result["owner"] = "user"
		}
		if refs, ok := d["evidence_refs"].([]any); ok {
			for _, v := range refs {
				if ref := object(v); ref["kind"] == "conversation" {
					result["conversation_id"] = ref["id"]
					break
				}
			}
		}
	}
	if due := object(result["due"]); due != nil && due["kind"] != "instant" {
		result["due_at"] = nil
	}
	maps.Copy(result, document{"id": id, "task_id": id, "status": "active", "completed": false, "source": d["source_surface"], "provenance": d["evidence_refs"], "sort_order": 0, "indent_level": 0, "created_at": w.now, "updated_at": w.now})
	for _, key := range []string{"goal_id", "workstream_id", "capture_confidence", "ownership_confidence", "candidate_id", "account_generation", "idempotency_key"} {
		result[key] = d[key]
	}
	return result
}

func (w *promotionWrite) creationReceipt(taskID string, d document) document {
	return document{
		"receipt_id": stable("task-create", taskID, strconv.FormatInt(w.gen, 10)),
		"task_id":    taskID, "revision": 1, "operation": "create", "after_status": "active",
		"source_channel": "conversation", "actor_kind": "authenticated_owner", "actor_id": w.uid,
		"event_at": w.now, "evidence_refs": withoutNulls(d["evidence_refs"]),
		"idempotency_key": d["idempotency_key"], "history_coverage": "reminder_creation_only",
	}
}

// The service checks missing links before opening the writer tickets.
// Resolution checks them again in the same transaction as the task.
func (p Promoter) checkLinks(ctx context.Context, c apix.Call, d document) error {
	if d["goal_id"] == nil && d["workstream_id"] == nil {
		return nil
	}
	return p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		err := links(d).check(func(parts ...string) (document, error) {
			var row document
			_, e := tx.Get(parts, &row)
			return row, e
		})
		if _, ok := errors.AsType[stagedtasks.ResolutionConflictError](err); ok {
			return &apix.Error{Status: 500, Reason: "promotion_failed", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
		}
		return err
	})
}

const errEndedTaskGoal = stagedtasks.ResolutionConflictError("ended goal cannot receive new task links")

func (w *promotionWrite) validateLinks(d document) error {
	return w.validateTaskLinks(links(d), errEndedTaskGoal)
}

func (w *promotionWrite) validateTaskLinks(l taskLinks, endedConflict stagedtasks.ResolutionConflictError) error {
	for _, key := range []string{"goal", "workstream"} {
		value := l.goal
		if key == "workstream" {
			value = l.stream
		}
		if value == nil {
			continue
		}
		id, ok := value.(string)
		if !ok {
			return stagedtasks.ResolutionConflictError(key + " does not exist")
		}
		linked, err := w.get(key+"s", id)
		if err != nil {
			return err
		}
		if linked == nil {
			return stagedtasks.ResolutionConflictError(key + " does not exist")
		}
		if err = w.checkLink(l, key, linked, endedConflict); err != nil {
			return err
		}
	}
	return nil
}

func (w *promotionWrite) checkLink(l taskLinks, key string, linked document, endedConflict stagedtasks.ResolutionConflictError) error {
	gen, valid := storedInt(linked["account_generation"])
	if !valid && linked["account_generation"] != nil || gen != w.gen {
		return stagedtasks.ResolutionConflictError(key + " account generation mismatch")
	}
	ended := linked["status"] == "achieved" || linked["status"] == "abandoned" || linked["status"] == nil && linked["is_active"] == false
	if key == "goal" && ended && endedConflict != "" {
		return endedConflict
	}
	if key == "workstream" && linked["goal_id"] != l.goal {
		return stagedtasks.ResolutionConflictError("task goal_id must match workstream goal_id")
	}
	return nil
}

// Leave configured providers to the existing integration sweeper.
func (p Promoter) finishLocal(ctx context.Context, c apix.Call, gen int64, id string) error {
	return p.write(ctx, c, gen, func(w *promotionWrite) error {
		row, e := w.get(outbox, id)
		if e != nil || row["status"] != "pending" || row["account_generation"] != gen {
			return e
		}
		if p.RemindersDisabled && suppressReminder(row) {
			maps.Copy(row, document{"status": "suppressed", "resolution_reason": "reminder_policy_disabled", "updated_at": w.now})
			return w.set(outbox, id, row)
		}
		configured, e := w.hasIntegration()
		if e != nil || configured {
			return e
		}
		// Local dispatch has no provider IO. Settle the pending row in the
		// same transaction as its claim and task visibility check.
		maps.Copy(row, document{"attempt_count": 1, "claimed_at": w.now, "updated_at": w.now, "provider_attempt_outcome": "not_sent", "external_task_id": nil})
		task, e := w.get("action_items", stringField(row, "task_id"))
		if e != nil {
			return e
		}
		maps.Copy(row, document{"status": "completed", "completed_at": w.now, "updated_at": w.now, "lease_token": nil, "last_error_text": nil, "dead_letter_reason": nil})
		if task == nil || rules.Fields(task).Hidden() || rules.Fields(task).Deleted() {
			maps.Copy(row, document{"status": "failed", "last_error_text": "task_not_found", "completed_at": nil, "available_at": w.now.Add(30 * time.Second)})
		}
		return w.set(outbox, id, row)
	})
}

func suppressReminder(row document) bool {
	outcome, attempted := row["provider_attempt_outcome"]
	return row["policy_revision"] == "explicit-reminders-v1" && stringField(row, "external_task_id") == "" && (!attempted || outcome == "not_sent")
}

func (w *promotionWrite) hasIntegration() (bool, error) {
	user, err := w.get()
	if err != nil {
		return false, err
	}
	key := stringField(user, "default_task_integration")
	if key == "" {
		return false, nil
	}
	integration, err := w.get("task_integrations", key)
	return pyvalue.Truthy(integration["connected"]), err
}

func (w *promotionWrite) dispatchRow(id, taskID string) document {
	return document{"candidate_id": id, "outbox_id": id, "task_id": taskID, "account_generation": w.gen, "status": "pending", "attempt_count": 0, "created_at": w.now, "updated_at": w.now}
}

// promotedTask mirrors the read codec, keeping absent optional fields absent.
func promotedTask(id string, row document) document {
	task := document{"id": id, "owner": "unknown", "source": "legacy", "provenance": []any{}, "sort_order": 0, "indent_level": 0, "status": "active"}
	if pyvalue.Truthy(row["completed"]) {
		task["status"] = "completed"
	}
	for _, key := range []string{
		"task_id", "reminder_origin", "creation_receipt", "description", "status", "completed", "goal_id", "workstream_id",
		"owner", "due", "due_at", "due_confidence", "source", "provenance", "priority", "sort_order", "indent_level", "recurrence_rule",
		"recurrence_parent_id", "created_at", "updated_at", "completed_at", "superseded_by", "conversation_id", "is_locked",
		"exported", "export_date", "export_platform", "apple_reminder_id", "candidate_id", "account_generation", "idempotency_key",
		"capture_confidence", "ownership_confidence", "metadata", "category", "relevance_score", "deleted",
	} {
		if v, ok := row[key]; ok {
			task[key] = v
		}
	}
	if task["completed"] == nil {
		task["completed"] = task["status"] == "completed"
	}
	for _, key := range []string{"created_at", "updated_at", "due_at", "completed_at"} {
		if v, ok := task[key].(string); ok && v != "" {
			parsed, err := time.Parse(time.RFC3339Nano, v)
			if err != nil {
				parsed, err = time.Parse("2006-01-02T15:04:05", v)
			}
			if err != nil {
				parsed, err = time.Parse(time.DateOnly, v)
			}
			if err != nil {
				delete(task, key)
			} else {
				task[key] = parsed.UTC()
			}
		}
	}
	return task
}
