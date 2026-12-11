package stagedtaskstore

import (
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
)

func controlGeneration(data map[string]any) int64 {
	for key := range data {
		switch key {
		case "chat_first_ui_enabled", "account_generation":
		case "workflow_mode":
			if !oneOf(data[key], "off", "shadow", "write", "read") {
				return 0
			}
		default:
			return 0
		}
	}
	generation, _ := storedInt(data["account_generation"])
	return max(0, generation)
}

func storedInt(value any) (int64, bool) {
	switch v := value.(type) {
	case int64:
		return v, true
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		return n, err == nil
	case float64:
		if v >= -0x1p63 && v < 0x1p63 && math.Trunc(v) == v {
			return int64(v), true
		}
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}

func oneOf(value any, allowed ...string) bool {
	text, ok := value.(string)
	return ok && slices.Contains(allowed, text)
}

func sizedString(value any, minChars, maxChars int) bool {
	text, ok := value.(string)
	n := utf8.RuneCountInString(text)
	return ok && n >= minChars && n <= maxChars
}

func validID(value any) bool {
	text, ok := value.(string)
	return ok && stagedtasks.ValidStableID(text)
}

func instant(value any) (time.Time, bool) {
	switch stamp := value.(type) {
	case time.Time:
		return stamp.UTC(), true
	case string:
		t, err := time.Parse(time.RFC3339Nano, stamp)
		return t, err == nil
	default:
		return time.Time{}, false
	}
}

func fields(raw map[string]any, defaults stagedtasks.Document) stagedtasks.Document {
	for key := range raw {
		if _, ok := defaults[key]; !ok {
			return nil
		}
	}
	maps.Copy(defaults, raw)
	return defaults
}

func candidateDocument(raw map[string]any, generation int64) stagedtasks.Document {
	row := fields(raw, stagedtasks.Document{
		"subject_kind": nil, "proposed_action": nil, "task_id": nil, "task_change": nil,
		"workstream_proposal": nil, "capture_confidence": nil, "ownership_confidence": nil,
		"goal_id": nil, "workstream_id": nil, "evidence_refs": nil, "source_surface": nil,
		"compatibility": nil, "reminder_origin": nil, "creation_receipt": nil, "candidate_id": nil,
		"status": "pending", "account_generation": nil, "idempotency_key": nil, "resolution_reason": nil,
		"result_task_id": nil, "result_workstream_id": nil, "created_at": nil, "resolved_at": nil, "expires_at": nil,
	})
	current, validGeneration := storedInt(row["account_generation"])
	if !validGeneration || current != generation || !validID(row["candidate_id"]) || !validID(row["idempotency_key"]) ||
		!sizedString(row["source_surface"], 1, 64) || !oneOf(row["status"], "pending", "accepted", "rejected", "expired") {
		return nil
	}
	row["account_generation"] = current
	for _, key := range []string{"goal_id", "workstream_id", "result_task_id", "result_workstream_id"} {
		if row[key] != nil && !validID(row[key]) {
			return nil
		}
	}
	if !candidateDates(row) || !resolutionValid(row) || !candidateEnvelope(row) || !candidateProposal(row) {
		return nil
	}
	return row
}

func candidateDates(row stagedtasks.Document) bool {
	for _, key := range []string{"created_at", "resolved_at", "expires_at"} {
		if row[key] == nil && key != "created_at" {
			continue
		}
		stamp, ok := instant(row[key])
		if !ok {
			return false
		}
		row[key] = stamp
	}
	return true
}

func resolutionValid(row stagedtasks.Document) bool {
	if row["status"] == "pending" && (row["resolved_at"] != nil || row["resolution_reason"] != nil) ||
		row["status"] != "pending" && row["resolved_at"] == nil {
		return false
	}
	if row["status"] == "accepted" && (row["subject_kind"] == "task" && row["result_task_id"] == nil ||
		row["subject_kind"] == "workstream" && row["result_workstream_id"] == nil) {
		return false
	}
	return (row["resolution_reason"] == nil || sizedString(row["resolution_reason"], 0, 64)) &&
		(row["creation_receipt"] == nil || object(row["creation_receipt"]) != nil)
}

func candidateEnvelope(row stagedtasks.Document) bool {
	if !boundedConfidence(row, "capture_confidence") || !boundedConfidence(row, "ownership_confidence") {
		return false
	}
	evidence, ok := row["evidence_refs"].([]any)
	if !ok || len(evidence) == 0 {
		return false
	}
	refs := make([]any, 0, len(evidence))
	for _, value := range evidence {
		ref := evidenceRef(value)
		if ref == nil {
			return false
		}
		refs = append(refs, ref)
	}
	row["evidence_refs"] = refs
	if value := row["compatibility"]; value != nil {
		meta := candidateCompatibility(value)
		if meta == nil {
			return false
		}
		row["compatibility"] = meta
	}
	if value := row["reminder_origin"]; value != nil {
		origin := reminderOrigin(value)
		if origin == nil {
			return false
		}
		row["reminder_origin"] = origin
	}
	return true
}

func candidateCompatibility(value any) map[string]any {
	meta := fields(object(value), stagedtasks.Document{"category": nil, "metadata": nil, "relevance_score": nil})
	if object(value) == nil || meta == nil {
		return nil
	}
	for _, key := range []string{"metadata", "category"} {
		if _, ok := meta[key].(string); meta[key] != nil && !ok {
			return nil
		}
	}
	if raw := meta["relevance_score"]; raw != nil {
		score, ok := storedInt(raw)
		if !ok || score < 0 || score > 1000 {
			return nil
		}
		meta["relevance_score"] = score
	}
	return meta
}

func boundedConfidence(row stagedtasks.Document, key string) bool {
	return nonnegativeNumber(row, key, 1)
}

func nonnegativeNumber(row stagedtasks.Document, key string, upper float64) bool {
	var score float64
	switch value := row[key].(type) {
	case float64:
		score = value
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
		if err != nil {
			return false
		}
		score = parsed
	default:
		parsed, ok := storedInt(value)
		if !ok {
			return false
		}
		score = float64(parsed)
	}
	row[key] = score
	return score >= 0 && score <= upper
}

func object(raw any) map[string]any {
	if obj, ok := raw.(map[string]any); ok {
		return obj
	}
	return nil
}

func evidenceRef(value any) map[string]any {
	ref := fields(object(value), stagedtasks.Document{
		"kind": nil, "id": nil, "version": nil, "scope": nil, "device_id": nil, "excerpt_hash": nil,
		"transcript_segment_ids": nil, "start_seconds": nil, "end_seconds": nil,
	})
	if !validID(ref["id"]) || !oneOf(ref["kind"], "conversation", "memory_item", "workstream_event", "artifact", "chat_message", "local_screen", "external") {
		return nil
	}
	switch ref["scope"] {
	case "canonical":
		if ref["device_id"] != nil || ref["kind"] == "local_screen" {
			return nil
		}
	case "device_local":
		if !validID(ref["device_id"]) {
			return nil
		}
	default:
		return nil
	}
	if !validEvidenceMetadata(ref) {
		return nil
	}
	return ref
}

func validEvidenceMetadata(ref stagedtasks.Document) bool {
	if ref["version"] != nil && !sizedString(ref["version"], 0, 128) {
		return false
	}
	if raw := ref["excerpt_hash"]; raw != nil {
		hash, ok := raw.(string)
		if !ok || len(hash) != 64 || strings.Trim(hash, "0123456789abcdef") != "" {
			return false
		}
	}
	if raw := ref["transcript_segment_ids"]; raw != nil {
		ids, ok := raw.([]any)
		if !ok || slices.ContainsFunc(ids, func(id any) bool { return !validID(id) }) {
			return false
		}
	}
	for _, key := range []string{"start_seconds", "end_seconds"} {
		if ref[key] != nil && !nonnegativeNumber(ref, key, math.MaxFloat64) {
			return false
		}
	}
	start, hasStart := ref["start_seconds"].(float64)
	end, hasEnd := ref["end_seconds"].(float64)
	return !hasStart || !hasEnd || start <= end
}

func reminderOrigin(value any) map[string]any {
	origin := fields(object(value), stagedtasks.Document{
		"policy_revision": "explicit-reminders-v1", "input_revision": nil, "speaker_evidence_revision": nil,
		"source_at": nil, "extracted_at": nil, "review_reason": nil,
	})
	if !sizedString(origin["input_revision"], 1, 128) || !sizedString(origin["speaker_evidence_revision"], 1, 128) ||
		origin["policy_revision"] != "explicit-reminders-v1" ||
		(origin["review_reason"] != nil && origin["review_reason"] != "owner_unresolved") {
		return nil
	}
	stamp, ok := instant(origin["extracted_at"])
	if !ok {
		return nil
	}
	origin["extracted_at"] = stamp
	if origin["source_at"] != nil {
		source, ok := instant(origin["source_at"])
		if !ok {
			return nil
		}
		origin["source_at"] = source
	}
	return origin
}

func candidateProposal(row stagedtasks.Document) bool {
	action, ok := row["proposed_action"].(string)
	if !ok {
		return false
	}
	switch row["subject_kind"] {
	case "task":
		if row["workstream_proposal"] != nil || (action == "create" && row["task_id"] != nil) ||
			(action != "create" && !validID(row["task_id"])) {
			return false
		}
		row["task_change"] = taskPayload(row["task_change"], action)
		return object(row["task_change"]) != nil
	case "workstream":
		if action != "create" || row["task_change"] != nil || row["task_id"] != nil {
			return false
		}
		work := fields(object(row["workstream_proposal"]), stagedtasks.Document{"title": nil, "objective": nil, "anchor_task": nil})
		if !sizedString(work["title"], 1, 256) || !sizedString(work["objective"], 1, 2048) {
			return false
		}
		anchor := taskPayload(work["anchor_task"], "create")
		if anchor == nil {
			return false
		}
		work["anchor_task"] = anchor
		row["workstream_proposal"] = map[string]any(work)
		return true
	default:
		return false
	}
}

func taskPayload(value any, action string) map[string]any {
	raw := object(value)
	if len(raw) == 0 {
		return nil
	}
	defaults := stagedtasks.Document{
		"description": nil, "owner": "unknown", "due": nil, "due_at": nil, "due_confidence": nil, "priority": nil,
		"recurrence_rule": nil, "recurrence_parent_id": nil,
	}
	if action != "create" {
		defaults["owner"], defaults["status"], defaults["superseded_by"] = nil, nil, nil
	}
	task := fields(raw, defaults)
	if task == nil || (action == "create" || task["description"] != nil) && !sizedString(task["description"], 1, 4096) {
		return nil
	}
	if !validTaskFields(task, action) || !applyDue(task) {
		return nil
	}
	return task
}

func validTaskFields(task stagedtasks.Document, action string) bool {
	return validTaskAction(task, action) &&
		(task["owner"] == nil && action != "create" || oneOf(task["owner"], "user", "other", "unknown")) &&
		(task["priority"] == nil || oneOf(task["priority"], "high", "medium", "low")) &&
		(task["status"] == nil || oneOf(task["status"], "active", "completed", "cancelled", "superseded")) &&
		(task["recurrence_rule"] == nil || sizedString(task["recurrence_rule"], 0, 128)) &&
		(task["recurrence_parent_id"] == nil || validID(task["recurrence_parent_id"])) &&
		(task["superseded_by"] == nil || validID(task["superseded_by"])) &&
		(task["due_confidence"] == nil || boundedConfidence(task, "due_confidence"))
}

func validTaskAction(task stagedtasks.Document, action string) bool {
	switch action {
	case "create", "update":
		return true
	case "complete":
		return task["status"] == "completed"
	case "cancel":
		return task["status"] == "cancelled"
	case "supersede":
		return task["status"] == "superseded" && validID(task["superseded_by"])
	default:
		return false
	}
}

func applyDue(task stagedtasks.Document) bool {
	if task["due_at"] != nil {
		stamp, ok := instant(task["due_at"])
		if !ok {
			return false
		}
		task["due_at"] = stamp
	}
	if task["due"] == nil {
		return true
	}
	due := fields(object(task["due"]), stagedtasks.Document{
		"kind": nil, "date": nil, "timezone": nil, "instant": nil, "expression": nil, "year_basis": nil, "reason": nil,
	})
	if due["expression"] != nil && !sizedString(due["expression"], 0, 512) ||
		due["reason"] != nil && !sizedString(due["reason"], 0, 128) ||
		due["year_basis"] != nil && !oneOf(due["year_basis"], "spoken", "source_relative", "next_future_occurrence") {
		return false
	}
	if !validDuePrecision(task, due) || !validDueZone(due["timezone"]) {
		return false
	}
	task["due"] = map[string]any(due)
	return true
}

func validDuePrecision(task, due stagedtasks.Document) bool {
	switch due["kind"] {
	case "instant":
		stamp, ok := instant(due["instant"])
		if !ok || !sizedString(due["timezone"], 1, 128) || due["date"] != nil {
			return false
		}
		if existing, ok := task["due_at"].(time.Time); ok && !existing.Equal(stamp) {
			return false
		}
		due["instant"], task["due_at"] = stamp, stamp
		return true
	case "date":
		date, ok := due["date"].(string)
		_, err := time.Parse("2006-01-02", date)
		return ok && err == nil && sizedString(due["timezone"], 1, 128) && due["instant"] == nil && task["due_at"] == nil
	case "none", "unresolved":
		return due["date"] == nil && due["instant"] == nil && task["due_at"] == nil &&
			(due["kind"] == "none" || sizedString(due["reason"], 1, 128))
	default:
		return false
	}
}

func validDueZone(value any) bool {
	if value == nil || value == "" {
		return true
	}
	label, ok := value.(string)
	if !ok {
		return false
	}
	_, err := time.LoadLocation(label)
	return err == nil
}
