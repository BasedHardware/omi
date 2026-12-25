package memorystore

import "slices"

const (
	sourceStates    = "active missing tombstoned purged"
	sourceReasons   = "ephemeral_already_missing dropped_before_copy deleted_by_user account_purged copy_failed explicit_loss not_applicable"
	preservation    = "preserved " + sourceReasons
	redactionStates = "active redacted tombstoned purged"
)

func (f fields) evidence() (active, valid bool) {
	if _, exists := f["evidence"]; !exists {
		return false, true
	}
	list, ok := f["evidence"].([]any)
	if !ok {
		return false, false
	}
	for _, raw := range list {
		record, ok := raw.(map[string]any)
		if !ok || !fields(record).validEvidence() {
			return false, false
		}
		active = active || record["source_state"] == nil || record["source_state"] == "active"
	}
	return active, true
}

func (f fields) validEvidence() bool {
	const identities = "source_id source_version conversation_id content_hash lineage_id client_device_id"
	if !f.shape("evidence_id source_type artifact_preservation",
		identities+" source_signal extractor_id extractor_version independence_group attribution patch_id commit_id",
		"", "", "", "") || !f.nonblank("evidence_id source_type "+identities) ||
		!f.enum("artifact_preservation", preservation) ||
		!f.defaultEnum("source_state", sourceStates) ||
		!f.defaultEnum("provenance_visibility", "visible redacted hidden") ||
		!f.defaultEnum("redaction_status", redactionStates) ||
		!f.defaultEnum("encryption_or_redaction_status", redactionStates) ||
		(f["source_state_reason"] != nil && !f.enum("source_state_reason", sourceReasons)) ||
		!f.dateFields("captured_at", true) || !f.check("quote_refs", false, mapList) {
		return false
	}
	if f["capture_confidence"] != nil {
		n, ok := number(f["capture_confidence"])
		if !ok || !(n >= 0 && n <= 1) {
			return false
		}
	}
	source := f.text("source_id")
	if f["source_state"] == nil || f["source_state"] == "active" {
		if source == "" || f.text("source_version") == "" {
			return false
		}
	} else if f["source_state_reason"] == nil {
		return false
	}
	if conversation := f.text("conversation_id"); conversation != "" && f["source_type"] == "conversation" &&
		source != "" && conversation != source {
		return false
	}
	return f.check("artifact_refs", false, func(v any) bool {
		list, ok := v.([]any)
		return ok && slices.IndexFunc(list, func(item any) bool {
			doc, ok := item.(map[string]any)
			a := fields(doc)
			const identity = "artifact_id uri checksum"
			return !ok || !a.shape("preservation", identity, "", "", "size_bytes", "") ||
				!a.nonblank(identity) || a["preservation"] != f["artifact_preservation"]
		}) == -1
	})
}

func mapList(v any) bool {
	list, ok := v.([]any)
	return ok && slices.IndexFunc(list, func(item any) bool { return !isMap(item) }) == -1
}
