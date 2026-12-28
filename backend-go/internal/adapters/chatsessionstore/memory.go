package chatsessionstore

import (
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// MemoryService.fetch validates the canonical row before projecting its promotion.
func activeMemory(row map[string]any, owner, id string) bool {
	if row["memory_id"] != id || row["uid"] != owner || row["status"] != "active" || blank(row["content"]) || blank(row["visibility"]) {
		return false
	}
	version, ok := laxInt(row["version"])
	if !ok || version < 1 || !validMemoryDates(row) || !validMemoryEvidence(row) || !validLedger(row) {
		return false
	}
	promotion, ok := row["promotion"].(map[string]any)
	if !ok && row["promotion"] != nil || pyvalue.WithNumber(promotion["is_locked"]) {
		return false
	}
	switch row["tier"] {
	case "long_term":
		_, valid := laxInt(row["ledger_sequence"])
		if !valid || textOr(row["ledger_commit_id"], "") == "" || row["processing_state"] != "processed" {
			return false
		}
		return promotion["admission_receipt"] == nil || row["graph_ready"] == true && pyvalue.WithNumber(row["graph_assertion_id"]) && pyvalue.WithNumber(row["graph_plan_hash"])
	case "short_term", "archive":
		return oneOf(row["processing_state"], "pending", "processed", "blocked")
	}
	return false
}

func blank(value any) bool { return strings.TrimSpace(textOr(value, "")) == "" }

func oneOf(value any, options ...string) bool {
	v, ok := value.(string)
	return ok && slices.Contains(options, v)
}

func validMemoryDates(row map[string]any) bool {
	captured := datetime(row["captured_at"])
	if captured.IsZero() || datetime(row["updated_at"]).Before(captured) {
		return false
	}
	for _, name := range []string{"valid_from", "valid_to", "expires_at"} {
		if row[name] != nil && datetime(row[name]).IsZero() {
			return false
		}
	}
	if row["tier"] == "short_term" && !datetime(row["expires_at"]).After(captured) {
		return false
	}
	start := datetime(row["valid_from"])
	if start.IsZero() {
		start = captured
	}
	return row["valid_to"] == nil || !datetime(row["valid_to"]).Before(start)
}

func validMemoryEvidence(row map[string]any) bool {
	if !oneOf(row["source_state"], "active", "missing", "tombstoned", "purged") {
		return false
	}
	labels, ok := row["sensitivity_labels"].([]any)
	if !ok {
		return false
	}
	for _, label := range labels {
		if optionalText(label) == nil {
			return false
		}
	}
	asserted, ok := row["user_asserted"].(bool)
	if !ok {
		return false
	}
	entries, ok := row["evidence"].([]any)
	if _, present := row["evidence"]; present && !ok {
		return false
	}
	active := false
	for _, entry := range entries {
		ref, isMap := entry.(map[string]any)
		if !isMap || !validReference(ref) {
			return false
		}
		active = active || ref["source_state"] == nil || ref["source_state"] == "active"
	}
	return row["source_state"] != "active" || asserted || active
}

func validReference(ref map[string]any) bool {
	if blank(ref["evidence_id"]) || blank(ref["source_type"]) || !oneOf(ref["artifact_preservation"], "preserved", "ephemeral_already_missing", "dropped_before_copy", "deleted_by_user", "account_purged", "copy_failed", "explicit_loss", "not_applicable") {
		return false
	}
	if ref["source_type"] == "conversation" && ref["conversation_id"] != nil && ref["source_id"] != nil && textOr(ref["conversation_id"], "") != textOr(ref["source_id"], "") {
		return false
	}
	if state, present := ref["source_state"]; present && state != "active" {
		return oneOf(state, "missing", "tombstoned", "purged") && !blank(ref["source_state_reason"])
	}
	return !blank(ref["source_id"]) && !blank(ref["source_version"])
}

func validLedger(row map[string]any) bool {
	if v, ok := row["subject_scope"]; ok && !oneOf(v, "primary_user", "user_owned_project", "user_relationship", "third_party") {
		return false
	}
	if v, ok := row["curation_weight"]; ok {
		weight, valid := laxInt(v)
		if !valid || weight < -100 || weight > 100 {
			return false
		}
	}
	kind, ok := row["kind"]
	if !ok {
		kind = "fact"
	}
	if !oneOf(kind, "fact", "document", "trigger") {
		return false
	}
	trigger, ok := row["trigger_condition"].(map[string]any)
	if _, present := row["trigger_condition"]; present && !ok {
		return false
	}
	slot := strings.Join(strings.Fields(strings.ReplaceAll(strings.ToLower(textOr(row["slot"], "")), "-", "_")), "_")
	if (kind == "trigger") != (len(trigger) > 0) || kind != "fact" && slot != "" {
		return false
	}
	return validLedgerContent(row, kind, slot, len(trigger))
}

func validLedgerContent(row map[string]any, kind any, slot string, conditions int) bool {
	reason := row["write_reason"]
	if reason != nil && !oneOf(reason, "direct_user_statement", "explicit_remember", "agent_reusable_conclusion", "recurring_workflow", "standing_trigger", "onboarding", "daily_reconciliation", "legacy_migration") {
		return false
	}
	if row["ledger_schema_version"] != "knowledge_ledger.v1" {
		return true
	}
	if reason == nil || reason != "legacy_migration" && row["intent_backed"] != true || conditions > 13 || utf8.RuneCountInString(slot) > 64 || utf8.RuneCountInString(textOr(row["content"], "")) > 4000 {
		return false
	}
	if kind == "document" {
		return !blank(row["body"]) && utf8.RuneCountInString(textOr(row["body"], "")) <= 24000
	}
	return row["body"] == nil
}
