package main

import (
	"encoding/json"
	"strings"
)

const settledOutboxPathPrefix = "/derived_documents/sync_reprocess_outbox~1"

func approvedSettledOutboxDifference(path string, python, goRun *observation) string {
	suffix, ok := strings.CutPrefix(path, settledOutboxPathPrefix)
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
	if !pyOK || !goOK {
		return ""
	}
	if field == "claim_attempts" && dormantOutboxCounter(pyReceipt) && dormantOutboxCounter(goReceipt) {
		return "R-20261203-08: Python push and pull ignore claim attempts on dormant, unleased outbox rows"
	}
	if !settledOutboxReceipt(pyReceipt) || !settledOutboxReceipt(goReceipt) {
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

// Platform ruling 01a239da-72b5-779a-8892-c79020bbff04.
// A pre-wipe difference qualifies only if both final views lack that receipt.
func reviewClearedSummarySeenBy(diffs []difference, python, goRun *observation, pythonAfterWipe, goAfterWipe map[string]any) {
	for i := range diffs {
		diff := &diffs[i]
		if diff.Kind != "different_value" || diff.Reason != "" {
			continue
		}
		suffix, ok := strings.CutPrefix(diff.Path, settledOutboxPathPrefix)
		if !ok {
			continue
		}
		id, field, ok := strings.Cut(suffix, "/")
		if !ok || id == "" || field != "summary_seen_by" {
			continue
		}
		key := "sync_reprocess_outbox/" + id
		_, pythonRetained := pythonAfterWipe[key]
		_, goRetained := goAfterWipe[key]
		if pythonRetained || goRetained {
			continue
		}
		pyReceipt, pyOK := python.Derived[key].(map[string]any)
		goReceipt, goOK := goRun.Derived[key].(map[string]any)
		if pyOK && goOK && clearedSummarySeenBy(pyReceipt, goReceipt) {
			diff.Reason = "matched inactive settled outbox receipts may clear the retained summary lease marker"
		}
	}
}

func clearedSummarySeenBy(python, goRun map[string]any) bool {
	if !settledOutboxReceipt(python) || !settledOutboxReceipt(goRun) {
		return false
	}
	pyVersion, pyVersionOK := integerValue(python["version"])
	goVersion, goVersionOK := integerValue(goRun["version"])
	token, tokenOK := python["summary_seen_by"].(string)
	goValue, goPresent := goRun["summary_seen_by"]
	return inactiveOutboxLease(python["lease_until"]) && inactiveOutboxLease(goRun["lease_until"]) &&
		pyVersionOK && goVersionOK && pyVersion == goVersion &&
		tokenOK && uuid4Hex.MatchString(token) && python["owner"] == token &&
		goPresent && goValue == nil
}

// The rollback reader rejects these rows before reading the attempt counter.
func dormantOutboxCounter(row map[string]any) bool {
	owner, hasOwner := row["owner"]
	if row["dormant"] != true || !hasOwner || owner != nil || !inactiveOutboxLease(row["lease_until"]) {
		return false
	}
	counter, present := row["claim_attempts"]
	attempts, integer := integerValue(counter)
	return !present || (integer && attempts >= 0)
}

func inactiveOutboxLease(value any) bool {
	if number, ok := value.(json.Number); ok {
		return equalNumbers(number, json.Number("0"))
	}
	lease, ok := integerValue(value)
	return ok && lease == 0
}

func settledOutboxReceipt(row map[string]any) bool {
	return row["dormant"] == true && row["summary_seen"] == true && row["uid"] == nil &&
		row["conversation_id"] == nil && row["dispatch"] == nil
}
