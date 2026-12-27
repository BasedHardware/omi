package memorystore

import (
	"bytes"
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

type reviewSource struct {
	id, owner, route string
	commit, hash     *string
	revision         int64
	active           bool
}

type fields map[string]any

// decodeReviewSource validates the persisted MemoryItem before exposing its authority fields.
func decodeReviewSource(raw map[string]any) (reviewSource, bool) {
	f := fields(raw)
	if !f.shape(
		"memory_id uid visibility tier status processing_state source_state",
		"content canonical_memory_id normalized_content_key ledger_commit_id source_commit_id content_hash primary_capture_device superseded_by subject_entity_id predicate graph_assertion_id graph_plan_hash ledger_schema_version slot body",
		"sensitivity_labels capture_device_ids",
		"version item_revision account_generation corroboration_count curation_weight",
		"ledger_sequence source_commit_sequence",
		"user_asserted kg_extracted graph_ready intent_backed",
	) || !f.required("content captured_at updated_at version user_asserted sensitivity_labels") ||
		!f.nonblank("memory_id uid visibility") {
		return reviewSource{}, false
	}
	if !f.enum("tier", "short_term long_term archive") ||
		!f.enum("status", "active superseded hidden tombstoned") ||
		!f.enum("processing_state", "pending processed blocked") ||
		!f.enum("source_state", sourceStates) ||
		!f.defaultEnum("kind", "fact document trigger") ||
		!f.defaultEnum("subject_scope", "primary_user user_owned_project user_relationship third_party") ||
		(f["write_reason"] != nil && !f.enum("write_reason", "direct_user_statement explicit_remember agent_reusable_conclusion recurring_workflow standing_trigger onboarding daily_reconciliation legacy_migration")) ||
		(f["confidence"] != nil && !isNumber(f["confidence"])) {
		return reviewSource{}, false
	}
	if !f.dateFields("captured_at updated_at", false) ||
		!f.dateFields("expires_at valid_from valid_to", true) ||
		!f.check("last_corroborated_at", true, validCorroborationDate) ||
		!f.maps("arguments trigger_condition") ||
		(f["promotion"] != nil && !isMap(f["promotion"])) {
		return reviewSource{}, false
	}
	activeEvidence, valid := f.evidence()
	if !valid || (f["source_state"] == "active" && !f.flag("user_asserted") && !activeEvidence) ||
		!f.validLifecycle() || !f.validLedger() {
		return reviewSource{}, false
	}
	route := f.object("promotion").text("route")
	revision := int64(1)
	if raw, present := f["item_revision"]; present {
		revision, _ = integer(raw)
	}
	return reviewSource{
		id: f.text("memory_id"), owner: f.text("uid"), route: route,
		commit: f.optionalString("ledger_commit_id"), hash: f.optionalString("content_hash"),
		revision: revision, active: f["status"] == "active",
	}, true
}

func (f fields) validLifecycle() bool {
	version, _ := integer(f["version"])
	captured, _ := date(f["captured_at"])
	updated, _ := date(f["updated_at"])
	active := f["status"] == "active"
	if version < 1 || updated.Before(captured) || (active && strings.TrimSpace(f.text("content")) == "") {
		return false
	}
	if f["tier"] == "short_term" {
		expires, ok := date(f["expires_at"])
		if !ok || !expires.After(captured) {
			return false
		}
	}
	if active && f["tier"] == "long_term" {
		if f.text("ledger_commit_id") == "" || f["ledger_sequence"] == nil || f["processing_state"] != "processed" {
			return false
		}
		promotion := f.object("promotion")
		if promotion["admission_receipt"] != nil &&
			(!f.flag("graph_ready") || f.text("graph_assertion_id") == "" || f.text("graph_plan_hash") == "") {
			return false
		}
	}
	if to, ok := date(f["valid_to"]); ok {
		from, ok := date(f["valid_from"])
		if !ok {
			from = captured
		}
		return !to.Before(from)
	}
	return true
}

func (f fields) validLedger() bool {
	weight, _ := integer(f["curation_weight"])
	trigger := f.object("trigger_condition")
	kind := f.text("kind")
	if kind == "" {
		kind = "fact"
	}
	slot := strings.Join(strings.Fields(strings.ReplaceAll(strings.ToLower(f.text("slot")), "-", "_")), "_")
	if weight < -100 || weight > 100 || (kind != "fact" && slot != "") ||
		((kind == "trigger") != (len(trigger) != 0)) || !validTrigger(trigger) {
		return false
	}
	if f["ledger_schema_version"] != "knowledge_ledger.v1" {
		return true
	}
	if utf8.RuneCountInString(f.text("content")) > 4000 || utf8.RuneCountInString(slot) > 64 ||
		len(trigger) > 13 || f["write_reason"] == nil || (!f.flag("intent_backed") && f["write_reason"] != "legacy_migration") {
		return false
	}
	if kind == "document" {
		body := f.text("body")
		return strings.TrimSpace(body) != "" && utf8.RuneCountInString(body) <= 24000
	}
	return f["body"] == nil
}

func validTrigger(trigger fields) bool {
	if len(trigger) == 0 {
		return true
	}
	if !jsonDocument(map[string]any(trigger)) {
		return false
	}
	var buf bytes.Buffer
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(trigger); err != nil {
		return false
	}
	// Python's compact json.dumps counts non-ASCII text as UTF-16 escapes.
	size := 0
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		switch {
		case r > 0xffff:
			size += 12
		case r > 0x7e:
			size += 6
		default:
			size++
		}
	}
	return size <= 8000
}

func jsonDocument(value any) bool {
	switch v := value.(type) {
	case nil, string, bool, int, int64, float64:
		return true
	case []any:
		return slices.IndexFunc(v, func(item any) bool { return !jsonDocument(item) }) == -1
	case map[string]any:
		for _, item := range v {
			if !jsonDocument(item) {
				return false
			}
		}
		return true
	default:
		return false
	}
}

func isString(v any) bool { _, ok := v.(string); return ok }
func isMap(v any) bool    { _, ok := v.(map[string]any); return ok }

func integer(v any) (int64, bool) {
	switch v := v.(type) {
	case int:
		return int64(v), true
	case int64:
		return v, true
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	case float64:
		if v >= math.MinInt64 && v < -float64(math.MinInt64) && math.Trunc(v) == v {
			return int64(v), true
		}
	case string:
		text := strings.TrimSpace(v)
		whole, fraction, decimal := strings.Cut(text, ".")
		if decimal && (fraction == "" || strings.Trim(fraction, "0") != "") {
			return 0, false
		}
		n, err := strconv.ParseInt(whole, 10, 64)
		return n, err == nil
	}
	return 0, false
}

func number(v any) (float64, bool) {
	switch v := v.(type) {
	case float64:
		return v, true
	case string:
		n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return n, err == nil
	default:
		n, ok := integer(v)
		return float64(n), ok
	}
}

func isNumber(v any) bool { _, ok := number(v); return ok }

func date(v any) (time.Time, bool) {
	switch v := v.(type) {
	case time.Time:
		return v, true
	case string:
		if t, ok := awareDateString(v); ok {
			return t, true
		}
	case bool:
		return time.Time{}, false
	}
	n, ok := number(v)
	if !ok || math.IsNaN(n) || math.IsInf(n, 0) {
		return time.Time{}, false
	}
	if math.Abs(n) > 2e10 {
		n /= 1000
	}
	seconds, fraction := math.Modf(n)
	t := time.Unix(int64(seconds), int64(fraction*1e9)).UTC()
	return t, t.Year() >= 1 && t.Year() <= 9999
}

func awareDateString(value string) (time.Time, bool) {
	if len(value) > len(time.DateOnly) {
		switch value[len(time.DateOnly)] {
		case 'T', 't', ' ', '_':
			value = value[:len(time.DateOnly)] + "T" + value[len(time.DateOnly)+1:]
		default:
			return time.Time{}, false
		}
		if base, found := strings.CutSuffix(value, "z"); found {
			value = base + "Z"
		}
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z07:00", "2006-01-02T15:04Z0700"} {
		if t, err := time.Parse(layout, value); err == nil && t.Year() >= 1 {
			return t, true
		}
	}
	return time.Time{}, false
}

func validCorroborationDate(value any) bool {
	if _, ok := date(value); ok {
		return true
	}
	text, ok := value.(string)
	if !ok {
		return false
	}
	for _, layout := range []string{time.DateOnly, time.DateTime, "2006-01-02T15:04:05", "2006-01-02T15:04"} {
		if t, err := time.Parse(layout, text); err == nil && t.Year() >= 1 {
			return true
		}
	}
	return false
}
