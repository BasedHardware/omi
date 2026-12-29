package memorystore

import (
	"cmp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func historyTime(t time.Time) string {
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	return t.Format(layout + "-07:00")
}

func historyCategory(raw string) string {
	switch raw {
	case "workflow", "manual", "system", "core", "hobbies", "lifestyle", "interests", "habits", "work", "skills", "learnings", "other", "auto":
		return raw
	default:
		return "interesting"
	}
}

func historyRow(f fields, reviewArchive bool) (productRow, []string) {
	p := f.object("promotion")
	subject := p.object("source_attribution").text("subject_attribution")
	switch subject {
	case "user", "third_party", "legacy_assumed":
	default:
		subject = "unknown"
	}
	tier := f.text("tier")
	if reviewArchive && tier == "archive" && p["route"] == "review" {
		tier = "short_term"
	}
	captured, _ := date(f["captured_at"])
	updated, _ := date(f["updated_at"])
	valid, ok := date(f["valid_from"])
	if !ok {
		valid = captured
	}
	args := productRow{}
	if raw, err := mcpoauth.CursorJSON(f["arguments"]); err == nil && len(raw) <= 8192 && f["arguments"] != nil {
		args = productRow(f.object("arguments"))
	}
	row := productRow{
		"id": f["memory_id"], "memory_id": f["memory_id"], "uid": f["uid"], "content": f.text("content"),
		"visibility": f["visibility"], "subject_attribution": subject, "arguments": args, "category": historyCategory(p.text("category")),
		"created_at": historyTime(captured), "updated_at": historyTime(updated), "valid_at": historyTime(valid),
		"memory_tier": tier, "layer": tier, "ledger_status": f["status"], "manually_added": f.flag("user_asserted"),
		"kind": cmp.Or(f.text("kind"), "fact"), "subject_scope": cmp.Or(f.text("subject_scope"), "primary_user"),
		"edited": false, "kg_extracted": false, "intent_backed": f.flag("intent_backed"), "curation_weight": 0,
		"trigger_condition": productRow{}, "tags": []string{}, "capture_device_ids": []string{},
		"qualifiers": productRow{}, "object_entity_ids": []string{}, "uncertainty_reasons": []string{},
		"user_review": p["user_review"],
	}
	for k := range strings.FieldsSeq("headline predicate capture_confidence veracity durability valid_to capture_context conversation_id scoring app_id data_protection_level invalid_at slot source_at extracted_at") {
		row[k] = nil
	}
	for k := range strings.FieldsSeq("primary_capture_device subject_entity_id ledger_schema_version body superseded_by canonical_memory_id write_reason") {
		row[k] = f[k]
	}
	for k := range strings.FieldsSeq("reviewed is_baseline is_locked is_read is_dismissed") {
		row[k] = p.flag(k)
	}
	if weight, ok := integer(f["curation_weight"]); ok {
		row["curation_weight"] = weight
	}
	for k := range strings.FieldsSeq("capture_device_ids trigger_condition") {
		if f[k] != nil {
			row[k] = f[k]
		}
	}
	if p["tags"] != nil {
		row["tags"] = p["tags"]
	}
	if stamp, exists := date(f["valid_to"]); exists {
		row["invalid_at"] = historyTime(stamp)
	}
	if slot := normalizedSlot(f); slot != "" {
		row["slot"] = slot
	}
	return row, historyEvidence(row, f, captured)
}

func historyEvidence(row productRow, f fields, captured time.Time) []string {
	var links []string
	var earliest time.Time
	list, ok := f["evidence"].([]any)
	if !ok {
		list = nil
	}
	out := make([]productRow, 0, len(list))
	for _, raw := range list {
		e, ok := raw.(productRow)
		if !ok {
			continue
		}
		evidence := historyEvidenceRow(f, fields(e), captured)
		if id := fields(e).text("source_id"); id != "" && e["source_type"] == "conversation" {
			row["conversation_id"] = id
			links = append(links, id)
		}
		if stamp, ok := date(evidence["captured_at"]); ok && (earliest.IsZero() || stamp.Before(earliest)) {
			earliest = stamp
			row["source_at"] = evidence["captured_at"]
		}
		out = append(out, evidence)
	}
	row["evidence"] = out
	return links
}

func historyEvidenceRow(f, e fields, captured time.Time) productRow {
	receipt := f.object("promotion").object("processing_receipt")
	signal := "unknown"
	if f.flag("user_asserted") {
		signal = "manual"
	}
	confidence, ok := number(e["capture_confidence"])
	if !ok {
		confidence = 0.5
	}
	r := productRow{
		"source_signal":      cmp.Or(e.text("source_signal"), signal),
		"extractor_id":       cmp.Or(e.text("extractor_id"), receipt.text("processor_id"), "unknown"),
		"extractor_version":  cmp.Or(e.text("extractor_version"), receipt.text("processor_version"), "unknown"),
		"independence_group": cmp.Or(e.text("independence_group"), e.text("lineage_id"), "unknown"),
		"capture_confidence": apix.Float(confidence), "redaction_status": cmp.Or(e.text("redaction_status"), "active"),
		"created_at": historyTime(captured), "captured_at": nil, "artifact_ref": productRow{}, "quote_refs": []productRow{},
	}
	for k := range strings.FieldsSeq("evidence_id source_id source_type client_device_id source_version lineage_id attribution") {
		r[k] = e[k]
	}
	if e["quote_refs"] != nil {
		r["quote_refs"] = e["quote_refs"]
	}
	if refs, ok := e["artifact_refs"].([]any); ok && len(refs) > 0 {
		ref, ok := refs[0].(productRow)
		if !ok {
			return r
		}
		result := productRow{}
		for k := range strings.FieldsSeq("artifact_id uri checksum preservation size_bytes") {
			result[k] = ref[k]
		}
		r["artifact_ref"] = result
	}
	if stamp, valid := date(e["captured_at"]); valid {
		r["created_at"] = historyTime(stamp)
		if cmp.Or(e.text("source_state"), "active") == "active" && r["redaction_status"] == "active" &&
			cmp.Or(e.text("encryption_or_redaction_status"), "active") == "active" {
			r["captured_at"] = r["created_at"]
		}
	}
	return r
}

// The Python projection calls bool() for flags, but validates user_review as
// an optional boolean. For example "false" is true only in the former.
func historyPromotion(p fields) bool {
	if p == nil {
		return true
	}
	for k := range strings.FieldsSeq("reviewed is_baseline is_locked is_read is_dismissed") {
		p[k] = promotionFlag(p[k])
	}
	if v := p["user_review"]; v != nil {
		b, ok := boolean(v)
		if !ok {
			return false
		}
		p["user_review"] = b
	}
	tags := p["tags"]
	if !promotionFlag(tags) {
		p["tags"] = []string{}
		return true
	}
	if s, ok := tags.(string); ok {
		p["tags"] = strings.Split(s, "")
		return true
	}
	return stringList(tags)
}

func promotionFlag(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case int64:
		return x != 0
	case float64:
		return x != 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	default:
		return true
	}
}

func normalizedSlot(f fields) string {
	return strings.Join(strings.FieldsFunc(strings.ToLower(strings.ReplaceAll(f.text("slot"), "-", "_")), pythonSpace), "_")
}
