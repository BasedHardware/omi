package main

import (
	"encoding/json"
	"strings"
)

func approvedSettledOutboxDifference(path string, python, goRun *observation) string {
	const prefix = "/derived_documents/sync_reprocess_outbox~1"
	suffix, ok := strings.CutPrefix(path, prefix)
	if !ok {
		return ""
	}
	id, field, ok := strings.Cut(suffix, "/")
	if !ok || id == "" {
		return ""
	}
	key := "sync_reprocess_outbox/" + id
	pyReceipt, pyOK := python.Derived[key].(map[string]any)
	goReceipt, goOK := goRun.Derived[key].(map[string]any)
	if !pyOK || !goOK || !settledOutboxReceipt(pyReceipt) || !settledOutboxReceipt(goReceipt) {
		return ""
	}
	py, pyPresent := pyReceipt[field]
	goValue, goPresent := goReceipt[field]
	// Platform ruling 01a2315d-dc87-7f21-8277-444c0f827813.
	switch field {
	case "first_pending_at", "latest_pending_at", "summary_deadline_at", "task_due_at":
		_, pyNumber := py.(json.Number)
		_, goNumber := goValue.(json.Number)
		if pyNumber && goNumber {
			return "settled outbox receipts carry numeric timestamps from independent replay runs"
		}
	case "owner", "summary_seen_by", "task_token":
		pyToken, pyString := py.(string)
		goToken, goString := goValue.(string)
		if pyString && goString && uuid4Hex.MatchString(pyToken) && uuid4Hex.MatchString(goToken) {
			return "settled outbox receipts carry per-attempt tokens"
		}
	case "deferred_reason":
		if pyPresent != goPresent && py == nil && goValue == nil {
			return "settled outbox readers treat a missing defer reason as null"
		}
	case "finalization_owner_parked":
		if (!pyPresent && goValue == false) || (!goPresent && py == false) {
			return "settled outbox readers treat a missing park flag as false"
		}
	}
	return ""
}

func settledOutboxReceipt(row map[string]any) bool {
	return row["dormant"] == true && row["summary_seen"] == true && row["uid"] == nil &&
		row["conversation_id"] == nil && row["dispatch"] == nil
}
