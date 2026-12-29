package memorystore

import (
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const legacyFlags = "reviewed is_locked is_baseline is_read is_dismissed manually_added edited kg_extracted intent_backed"

// DecodeStoredMemory decodes and validates a stored memory in place for memory reads and entity pages.
func DecodeStoredMemory(codec crypt.Codec, uid string, row map[string]any) bool {
	f := fields(row)
	if f["data_protection_level"] == "enhanced" {
		b, err := codec.Open(uid, f.text("content"))
		if err != nil {
			return false
		}
		f["content"] = string(b)
		if encoded, ok := f["evidence"].(string); ok {
			raw, openErr := codec.Open(uid, encoded)
			var evidence []any
			if openErr != nil || json.Unmarshal(raw, &evidence) != nil {
				return false
			}
			f["evidence"] = evidence
		}
	}

	return validLegacy(f) && validStoredEvidence(f)
}

func validStoredEvidence(f fields) bool {
	entries, present := f["evidence"].([]any)
	if !present {
		return f["evidence"] == nil
	}
	for _, v := range entries {
		raw, ok := v.(productRow)
		if !ok {
			return false
		}
		e := fields(raw)
		if !e.shape("evidence_id independence_group", "source_id client_device_id source_version lineage_id attribution", "", "", "", "source_usable") ||
			!e.check("source_type source_signal extractor_id extractor_version redaction_status", false, isString) ||
			!e.maps("artifact_ref") || !e.check("quote_refs", false, mapList) || !e.check("capture_confidence", false, isNumber) ||
			!e.dateFields("created_at", false) || !e.dateFields("captured_at", true) {
			return false
		}
	}
	return true
}

func validLegacy(f fields) bool {
	const text = "headline predicate subject_entity_id durability conversation_id scoring app_id data_protection_level superseded_by canonical_memory_id primary_capture_device ledger_schema_version slot body"
	if !f.shape("content", text, "object_entity_ids tags uncertainty_reasons capture_device_ids", "curation_weight", "", legacyFlags) ||
		!f.maps("arguments qualifiers trigger_condition") || !f.check("evidence", false, mapList) ||
		!f.check("user_review", true, isBoolean) || !f.check("capture_confidence veracity", true, isNumber) ||
		!f.dateFields("valid_at valid_to updated_at", true) || !f.defaultEnum("subject_attribution", "user third_party unknown legacy_assumed") {
		return false
	}
	for name, allowed := range map[string]string{
		"kind":          "fact document trigger",
		"subject_scope": "primary_user user_owned_project user_relationship third_party",
		"ledger_status": "active superseded hidden tombstoned",
		"write_reason":  "direct_user_statement explicit_remember agent_reusable_conclusion recurring_workflow standing_trigger onboarding daily_reconciliation legacy_migration",
	} {
		if f[name] != nil && !f.enum(name, allowed) {
			return false
		}
	}
	return true
}

// Legacy Evidence stores a single artifact and separate creation and capture
// times. It has no canonical processing receipt or artifact list.
func legacyEvidence(row productRow, list []any, created time.Time) ([]string, bool) {
	var links []string
	var earliest time.Time
	out := make([]productRow, 0, len(list))
	for _, v := range list {
		raw, ok := v.(productRow)
		if !ok {
			return nil, false
		}
		e := fields(raw)
		r := legacyEvidenceRow(e, created)
		if id := e.text("source_id"); id != "" && e["source_type"] == "conversation" {
			links = append(links, id)
		}
		if stamp, ok := date(e["captured_at"]); ok && (earliest.IsZero() || stamp.Before(earliest)) {
			earliest = stamp
			row["source_at"] = r["captured_at"]
		}
		out = append(out, r)
	}
	row["evidence"] = out
	return links, true
}

func legacyEvidenceRow(e fields, created time.Time) productRow {
	r := productRow{"source_type": "unknown", "source_signal": "unknown", "extractor_id": "unknown", "extractor_version": "unknown", "redaction_status": "active", "artifact_ref": productRow{}, "quote_refs": []productRow{}, "capture_confidence": apix.Float(0.5), "captured_at": nil}
	for k := range strings.FieldsSeq("evidence_id independence_group source_id client_device_id source_version lineage_id attribution") {
		r[k] = e[k]
	}
	for k := range strings.FieldsSeq("source_type source_signal extractor_id extractor_version redaction_status artifact_ref quote_refs") {
		if v, ok := e[k]; ok {
			r[k] = v
		}
	}
	if n, ok := number(e["capture_confidence"]); ok {
		r["capture_confidence"] = apix.Float(n)
	}
	if t, ok := date(e["created_at"]); ok {
		created = t
	}
	r["created_at"] = historyTime(created)
	if t, ok := date(e["captured_at"]); ok {
		r["captured_at"] = historyTime(t)
	}
	return r
}
