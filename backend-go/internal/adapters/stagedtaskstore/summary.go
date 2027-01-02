package stagedtaskstore

import (
	"context"
	"errors"
	"maps"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const unavailableSummary = "Summary action item is unavailable; refresh the conversation"

// PrepareSummary resolves an existing task link before taking a new semantic claim.
func (p Promoter) PrepareSummary(ctx context.Context, c apix.Call, gen int64, key string, selection stagedtasks.Document) (stagedtasks.Document, error) {
	var proposal, prior document
	err := New(p.docs).read(ctx, c, func(tx docstore.TenantReadTx, current int64) error {
		if current != gen {
			return stagedtasks.ErrResolutionGeneration
		}
		id := stringField(selection, "conversation_id")
		var conv document
		if _, err := tx.Get([]string{"conversations", id}, &conv); err != nil {
			return err
		}
		item, err := selectedItem(conv, selection)
		if err != nil {
			return err
		}
		proposal, err = summaryProposal(id, item)
		if err != nil {
			return err
		}
		prior = nil
		if target := stringField(item, "target_task_id"); target != "" {
			prior, err = linkedCandidate(tx, target, gen)
		}
		return err
	})
	if err != nil || prior != nil {
		return prior, err
	}
	return p.createCandidate(ctx, c, gen, key, proposal)
}

func selectedItem(conv, selection document) (document, error) {
	missing := failure(404, "Summary action item not found")
	if conv == nil || pyvalue.Truthy(conv["deleted"]) || playback.Quarantined(conv) {
		return nil, missing
	}
	if pyvalue.Truthy(conv["is_locked"]) {
		return nil, failure(409, "Conversation is locked")
	}
	items, ok := object(conv["structured"])["action_items"].([]any)
	index, valid := selection["action_item_index"].(int)
	if !ok || !valid || index < 0 || index >= len(items) {
		return nil, missing
	}
	raw := items[index]
	item := object(raw)
	if text, plain := raw.(string); plain {
		item = document{"description": text}
	}
	if item == nil || pyvalue.Truthy(item["deleted"]) {
		return nil, missing
	}
	if _, valid := item["description"].(string); !valid {
		return nil, failure(409, unavailableSummary)
	}
	if item["description"] != selection["expected_description"] {
		return nil, failure(409, "Summary action item changed; refresh the conversation")
	}
	if !pyvalue.Truthy(item["target_task_id"]) {
		if pyvalue.Truthy(item["completed"]) {
			return nil, failure(409, "Summary action item is already completed")
		}
		if item["candidate_action"] == "update" || item["candidate_action"] == "complete" {
			return nil, failure(409, "Summary action item does not create a task")
		}
	}
	return item, nil
}

func summaryProposal(id string, item document) (document, error) {
	if target := item["target_task_id"]; target != nil && !validID(target) {
		return nil, failure(409, unavailableSummary)
	}
	change := document{"description": item["description"], "due": item["due"]}
	if item["capture_owner"] != nil {
		change["owner"] = item["capture_owner"]
	}
	if raw := item["due_at"]; raw != nil {
		at, valid := instant(raw)
		if !valid {
			if _, err := time.Parse("2006-01-02T15:04:05", stringField(item, "due_at")); err == nil {
				return nil, failure(409, "Summary action item has an invalid due date")
			}
			return nil, failure(409, unavailableSummary)
		}
		change["due_at"], change["due_confidence"] = at, 1.0
	}
	ref := document{"id": id, "kind": "conversation", "scope": "canonical", "transcript_segment_ids": []any{}}
	if segments, ok := item["source_segment_ids"]; ok {
		ref["transcript_segment_ids"] = segments
	}
	if origin := object(item["reminder_origin"]); origin != nil {
		ref["version"] = origin["input_revision"]
	}
	d := document{"subject_kind": "task", "proposed_action": "create", "source_surface": "conversation", "task_change": change, "reminder_origin": item["reminder_origin"], "evidence_refs": []any{ref}}
	for _, k := range []string{"capture_confidence", "ownership_confidence"} {
		d[k] = item[k]
		if d[k] == nil {
			d[k] = 0.5
		}
	}
	if _, _, _, err := candidateDraft(d); err != nil {
		return nil, failure(409, unavailableSummary)
	}
	return d, nil
}

func linkedCandidate(tx docstore.TenantReadTx, target string, gen int64) (document, error) {
	conflict := failure(409, "Linked task is unavailable; refresh the conversation")
	var task, raw document
	if _, err := tx.Get([]string{"action_items", target}, &task); err != nil {
		return nil, err
	}
	id := stringField(task, "candidate_id")
	if !validID(id) {
		return nil, conflict
	}
	if _, err := tx.Get([]string{"candidates", id}, &raw); err != nil {
		return nil, err
	}
	candidate := candidateDocument(raw, gen)
	if candidate["status"] != "accepted" || candidate["result_task_id"] != target {
		return nil, conflict
	}
	gone, err := sourcesDeleted(tx, candidate)
	if err != nil {
		return nil, err
	}
	if gone(candidate) {
		return nil, conflict
	}
	return candidate, nil
}

type summaryLink struct {
	conversation string
	structured   document
	selected     document
}

func (w *promotionWrite) readSelection(selection, candidate document) (*summaryLink, error) {
	if candidate["subject_kind"] != "task" || candidate["proposed_action"] != "create" {
		return nil, stagedtasks.ResolutionConflictError("Summary promotion requires a task-create Candidate")
	}
	id := stringField(selection, "conversation_id")
	conv, err := w.get("conversations", id)
	if err != nil {
		return nil, err
	}
	item, err := selectedItem(conv, selection)
	if err != nil {
		if refused, ok := errors.AsType[*apix.Error](err); ok && refused.Status == 404 {
			return nil, stagedtasks.ErrResolutionMissing
		}
		return nil, err
	}
	proposal, err := summaryProposal(id, item)
	if err != nil {
		return nil, err
	}
	_, _, actual, err := candidateDraft(proposal)
	if err != nil {
		return nil, err
	}
	change := maps.Clone(object(candidate["task_change"]))
	change["goal_id"], change["workstream_id"] = candidate["goal_id"], candidate["workstream_id"]
	expected, err := semantic(change, candidate)
	if err != nil {
		return nil, err
	}
	if actual != expected {
		return nil, stagedtasks.ResolutionConflictError("Summary action item changed; refresh the conversation")
	}
	taskID := stringField(candidate, "result_task_id")
	if taskID == "" {
		taskID = w.id("task", stringField(candidate, "candidate_id"))
	}
	if item["target_task_id"] != nil && item["target_task_id"] != taskID {
		return nil, stagedtasks.ResolutionConflictError("Summary action item is linked to another task")
	}
	structured := object(conv["structured"])
	items, ok := structured["action_items"].([]any)
	index, valid := selection["action_item_index"].(int)
	if !ok || !valid {
		return nil, stagedtasks.ErrResolutionMissing
	}
	items[index] = item
	return &summaryLink{id, structured, item}, nil
}

func (s *summaryLink) link(w *promotionWrite, task string) error {
	s.selected["target_task_id"] = task
	ref, err := docstore.Doc("users", w.uid, "conversations", s.conversation)
	if err != nil {
		return err
	}
	version := func() string { return strings.ReplaceAll(uuid.NewString(), "-", "") }
	if err = w.tx.Update(ref, document{"structured": s.structured, "home_source_version": version()}); err != nil {
		return err
	}
	// Match the Python Home commit hook in the same transaction.
	control := document{"ready": false, "generation": version()}
	if s.conversation == "home_feed_control" {
		control["home_dirty"] = true
	} else {
		dirty, e := docstore.Doc("users", w.uid, "episode_links", s.conversation)
		if e != nil {
			return e
		}
		if e = w.tx.Merge(dirty, document{"home_dirty": true}); e != nil {
			return e
		}
	}
	receipt, err := docstore.Doc("users", w.uid, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	return w.tx.Merge(receipt, control)
}

func (s *summaryLink) replay(w *promotionWrite, taskID string) error {
	task, err := w.get("action_items", taskID)
	if err != nil {
		return err
	}
	if task == nil {
		return stagedtasks.ErrResolutionMissing
	}
	if gen, ok := storedInt(task["account_generation"]); ok && gen != 0 && gen != w.gen {
		return stagedtasks.ErrResolutionGeneration
	}
	if !pyvalue.Truthy(task["conversation_id"]) {
		ref, e := docstore.Doc("users", w.uid, "action_items", taskID)
		if e != nil {
			return e
		}
		if e = w.tx.Update(ref, document{"conversation_id": s.conversation, "updated_at": w.now}); e != nil {
			return e
		}
	}
	if s.selected["target_task_id"] == nil {
		return s.link(w, taskID)
	}
	return nil
}
