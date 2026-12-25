package memorystore

import (
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
)

// enrichMemory runs only on hosted list rows after visibility checks. Never copy
// a storage document into an MCP response, even when evidence is requested.
func enrichMemory(row productRow, source sourceRow, q mcpoauth.ReadQuery) {
	raw := fields(source.raw)
	meta := raw.object("promotion")
	subject := meta.object("source_attribution").text("subject_attribution")
	conversation := ""
	if source.legacy {
		meta = raw
		subject = raw.text("subject_attribution")
		conversation = raw.text("conversation_id")
		delete(row, "memory_tier")
	}
	if !slices.Contains([]string{"user", "third_party", "legacy_assumed"}, subject) {
		subject = "unknown"
	}
	row["subject_attribution"], row["visibility"] = subject, raw.text("visibility")
	switch tags := meta["tags"].(type) {
	case []string:
		if len(tags) > 0 {
			row["tags"] = tags
		}
	case []any:
		if len(tags) > 0 && stringList(tags) {
			row["tags"] = tags
		}
	}
	visible, conversation := collectEvidence(row, raw, conversation)
	setMemorySource(row, visible, conversation)
	captured, ok := date(row["source_at"])
	row["is_backfill"] = ok && memoryTime(row, "created_at").Sub(captured) > 7*24*time.Hour
	row["capture_confidence"], row["veracity"] = memoryConfidence(visible, subject)
	if q.IncludeEvidence && (q.Fields == nil || slices.Contains(q.Fields, "evidence")) {
		keys := strings.Fields("source_id source_type source_signal extractor_id extractor_version artifact_ref capture_confidence independence_group redaction_status created_at client_device_id source_version lineage_id attribution quote_refs captured_at extracted_at")
		for i, e := range visible {
			visible[i] = mcpoauth.Project(e, keys, "evidence_id")
		}
		row["evidence"] = visible
	}
}

func setMemorySource(row productRow, visible []productRow, conversation string) {
	var first fields
	if len(visible) > 0 {
		first = fields(visible[0])
	}
	if conversation == "" {
		conversation = first.text("conversation_id")
	}
	kind, id := first.text("source_type"), first.text("source_id")
	if id == "" {
		id = conversation
	}
	integration := strings.HasPrefix(kind, "integration:") && len(kind) > len("integration:")
	if kind != "conversation" && kind != "manual" && kind != "chat" && !integration {
		switch {
		case conversation != "":
			kind = "conversation"
		case row["manually_added"] == true:
			kind = "manual"
		default:
			kind = "unknown"
		}
	}
	row["conversation_id"], row["source_id"], row["source_type"] = nil, nil, kind
	if conversation != "" {
		row["conversation_id"] = conversation
	}
	if id != "" {
		row["source_id"] = id
	}
}

func collectEvidence(row productRow, raw fields, conversation string) ([]productRow, string) {
	evidence, ok := raw["evidence"].([]any)
	if !ok {
		evidence = nil
	}
	visible := []productRow{}
	for _, v := range evidence {
		e, ok := v.(productRow)
		if !ok || !visibleEvidence(e) {
			continue
		}
		visible = append(visible, e)
		if e["source_type"] == "conversation" && fields(e).text("source_id") != "" {
			conversation = fields(e).text("source_id")
		}
		for k, out := range map[string]string{"captured_at": "source_at", "extracted_at": "extracted_at"} {
			t, valid := date(e[k])
			prev, found := row[out].(time.Time)
			if valid && (!found || t.Before(prev)) {
				row[out] = t
			}
		}
	}
	return visible, conversation
}

func visibleEvidence(e productRow) bool {
	for _, key := range []string{"source_state", "redaction_status", "encryption_or_redaction_status"} {
		if e[key] != nil && e[key] != "active" {
			return false
		}
	}
	return e["provenance_visibility"] == nil || e["provenance_visibility"] == "visible"
}

// Same priors as models.memories.compute_veracity and config.memory_confidence.
func memoryConfidence(evidence []productRow, subject string) (any, any) {
	if len(evidence) == 0 {
		return nil, nil
	}
	groups := map[string]bool{}
	var first, highest float64
	for i, e := range evidence {
		f := fields(e)
		confidence, ok := number(e["capture_confidence"])
		if !ok {
			confidence = 0.5
		}
		if i == 0 {
			first = confidence
		}
		highest = max(highest, confidence)
		group := f.text("independence_group")
		if group == "" {
			group = f.text("lineage_id")
		}
		if group == "" {
			group = "unknown"
		}
		groups[group] = true
	}
	score := 0.45 + float64(len(groups)-1)*0.22
	if highest >= 0.85 {
		score += 0.08
	}
	if highest < 0.5 {
		score -= 0.12
	}
	if subject == "third_party" {
		score -= 0.08
	}
	return first, min(0.98, score)
}
