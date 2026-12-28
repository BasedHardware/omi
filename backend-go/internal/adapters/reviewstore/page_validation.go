package reviewstore

import (
	"strings"
	"time"
	"unicode/utf8"
)

func validCanonical(row map[string]any) bool {
	if _, ok := row["user_asserted"].(bool); !ok {
		return false
	}
	switch row["status"] {
	case "active", "hidden", "tombstoned", "superseded":
	default:
		return false
	}
	switch row["source_state"] {
	case "active", "missing", "tombstoned", "purged":
	default:
		return false
	}
	switch row["processing_state"] {
	case "pending", "blocked", "processed":
	default:
		return false
	}
	if !validLedger(row) || !validFactFields(row) {
		return false
	}
	switch row["tier"] {
	case "archive":
		return true
	case "short_term":
		expires, ok := row["expires_at"].(time.Time)
		created, dated := row["captured_at"].(time.Time)
		return ok && dated && expires.After(created)
	case "long_term":
		if row["status"] != "active" {
			return true
		}
		if !truthy(row["ledger_commit_id"]) || row["ledger_sequence"] == nil || row["processing_state"] != "processed" {
			return false
		}
		return asObject(row["promotion"])["admission_receipt"] == nil || truthy(row["graph_ready"]) && truthy(row["graph_assertion_id"]) && truthy(row["graph_plan_hash"])
	}
	return false
}

// Validate the stored model before applying the visibility policy. Invalid
// canonical rows go through the service error path, including inactive rows.
func validFactFields(row map[string]any) bool {
	if strings.TrimSpace(text(row["visibility"])) == "" {
		return false
	}
	for _, key := range []string{"content", "slot", "body", "ledger_commit_id", "predicate", "subject_entity_id", "graph_assertion_id", "graph_plan_hash"} {
		if !optionalText(row[key]) {
			return false
		}
	}
	if _, ok := row["content"]; !ok {
		return false
	}
	for _, k := range []string{"promotion", "trigger_condition", "arguments"} {
		if _, ok := row[k].(map[string]any); !ok && row[k] != nil {
			return false
		}
	}
	if _, ok := row["sensitivity_labels"].([]any); !ok {
		return false
	}
	for _, v := range list(row["sensitivity_labels"]) {
		if _, ok := v.(string); !ok {
			return false
		}
	}
	if evidence, ok := row["evidence"]; ok {
		if _, valid := evidence.([]any); !valid {
			return false
		}
	}
	return validInterval(row)
}

func validInterval(row map[string]any) bool {
	start, ok := row["captured_at"].(time.Time)
	if row["valid_from"] != nil {
		start, ok = row["valid_from"].(time.Time)
	}
	if !ok {
		return false
	}
	if row["valid_to"] == nil {
		return true
	}
	end, ok := row["valid_to"].(time.Time)
	return ok && !end.Before(start)
}

func validLedger(row map[string]any) bool {
	kind, exists := row["kind"]
	if !exists {
		kind = "fact"
	}
	if kind != "fact" && kind != "document" && kind != "trigger" {
		return false
	}
	slot := strings.TrimSpace(text(row["slot"]))
	trigger := asObject(row["trigger_condition"])
	if (kind == "trigger") != (len(trigger) > 0) || kind != "fact" && slot != "" {
		return false
	}
	switch row["subject_scope"] {
	case nil, "primary_user", "user_owned_project", "user_relationship", "third_party":
	default:
		return false
	}
	switch row["write_reason"] {
	case nil, "direct_user_statement", "explicit_remember", "agent_reusable_conclusion", "recurring_workflow", "standing_trigger", "onboarding", "daily_reconciliation", "legacy_migration":
	default:
		return false
	}
	if row["ledger_schema_version"] != "knowledge_ledger.v1" {
		return true
	}
	if row["write_reason"] == nil || row["write_reason"] != "legacy_migration" && row["intent_backed"] != true {
		return false
	}
	if utf8.RuneCountInString(text(row["content"])) > 4000 || utf8.RuneCountInString(slot) > 64 || len(trigger) > 13 {
		return false
	}
	if kind != "document" {
		return row["body"] == nil
	}
	body := text(row["body"])
	return strings.TrimSpace(body) != "" && utf8.RuneCountInString(body) <= 24000
}

func validEvidence(e map[string]any) bool {
	if strings.TrimSpace(text(e["evidence_id"])) == "" || strings.TrimSpace(text(e["source_type"])) == "" || text(e["artifact_preservation"]) == "" {
		return false
	}
	if !validPreservation(e) {
		return false
	}
	switch e["source_state"] {
	case nil, "active":
		if strings.TrimSpace(text(e["source_id"])) == "" || strings.TrimSpace(text(e["source_version"])) == "" {
			return false
		}
	case "missing", "tombstoned", "purged":
		if !truthy(e["source_state_reason"]) {
			return false
		}
	default:
		return false
	}
	return e["source_type"] != "conversation" || !truthy(e["conversation_id"]) || !truthy(e["source_id"]) || e["conversation_id"] == e["source_id"]
}

func validPreservation(e map[string]any) bool {
	switch e["artifact_preservation"] {
	case "preserved", "ephemeral_already_missing", "dropped_before_copy", "deleted_by_user", "account_purged", "copy_failed", "explicit_loss", "not_applicable":
	default:
		return false
	}
	for _, ref := range list(e["artifact_refs"]) {
		if asObject(ref)["preservation"] != e["artifact_preservation"] {
			return false
		}
	}
	for _, field := range []string{"redaction_status", "encryption_or_redaction_status"} {
		switch e[field] {
		case nil, "active", "redacted", "tombstoned", "purged":
		default:
			return false
		}
	}
	switch e["provenance_visibility"] {
	case nil, "visible", "hidden", "redacted":
		return true
	}
	return false
}
