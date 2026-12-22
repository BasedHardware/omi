package goals

import (
	"regexp"
	"time"
)

// DateTime parses a stored or requested date and time.
func DateTime(raw any) (time.Time, bool) {
	switch v := raw.(type) {
	case time.Time:
		return v, true
	case string:
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05Z07:00", "2006-01-02 15:04:05", time.DateOnly} {
			if t, err := time.Parse(layout, v); err == nil {
				return t, true
			}
		}
	}
	return time.Time{}, false
}

// Metric validates and fills the canonical metric fields.
func Metric(raw any) (Document, bool) {
	m, ok := raw.(Document)
	if !ok || rejectExtra(m, "type", "current", "target", "min", "max", "unit") != nil || !enum(m["type"], "boolean", "numeric", "scale") {
		return nil, false
	}
	out := Document{"type": m["type"], "unit": m["unit"], "min": nil, "max": nil}
	for _, key := range []string{"current", "target", "min", "max"} {
		value := m[key]
		if value == nil && (key == "min" || key == "max") {
			continue
		}
		n, ok := Number(value)
		if !ok {
			return nil, false
		}
		out[key] = n
	}
	if lo, ok := out["min"].(float64); ok {
		if hi, ok := out["max"].(float64); ok && lo > hi {
			return nil, false
		}
	}
	if out["unit"] != nil && !validString(out["unit"], 0, 64) {
		return nil, false
	}
	return out, true
}

// LegacyMetric projects numeric fields from a released goal.
func LegacyMetric(data Document) Document {
	kind := data["goal_type"]
	if !enum(kind, "boolean", "numeric", "scale") {
		kind = "scale"
	}
	current, _ := Number(data["current_value"])
	target, _ := Number(data["target_value"])
	lo, hi := data["min_value"], data["max_value"]
	if _, ok := Number(lo); lo != nil && !ok {
		lo = 0
	}
	if _, ok := Number(hi); hi != nil && !ok {
		hi = 10
	}
	m, _ := Metric(Document{"type": kind, "current": current, "target": target, "min": lo, "max": hi, "unit": data["unit"]})
	return m
}

func evidence(value any) bool {
	m, ok := value.(Document)
	if !ok || rejectExtra(m, "kind", "id", "version", "scope", "device_id", "excerpt_hash", "transcript_segment_ids", "start_seconds", "end_seconds") != nil {
		return false
	}
	if !stableID(m["id"]) || !enum(m["kind"], "conversation", "memory_item", "workstream_event", "artifact", "chat_message", "local_screen", "external") {
		return false
	}
	switch m["scope"] {
	case "canonical":
		if m["device_id"] != nil || m["kind"] == "local_screen" {
			return false
		}
	case "device_local":
		if !stableID(m["device_id"]) {
			return false
		}
	default:
		return false
	}
	return evidenceMetadata(m) && evidenceRange(m)
}

func evidenceMetadata(m Document) bool {
	if m["version"] != nil && !validString(m["version"], 0, 128) {
		return false
	}
	if value := m["excerpt_hash"]; value != nil {
		s, ok := value.(string)
		if !ok {
			return false
		}
		matched, err := regexp.MatchString(`^[a-f0-9]{64}$`, s)
		if err != nil || !matched {
			return false
		}
	}
	if value := m["transcript_segment_ids"]; value != nil {
		ids, ok := value.([]any)
		if !ok {
			return false
		}
		for _, id := range ids {
			if !stableID(id) {
				return false
			}
		}
	}
	return true
}

func evidenceRange(m Document) bool {
	for _, key := range []string{"start_seconds", "end_seconds"} {
		if m[key] == nil {
			continue
		}
		n, ok := Number(m[key])
		if !ok || n < 0 {
			return false
		}
		m[key] = n
	}
	start, hasStart := m["start_seconds"].(float64)
	end, hasEnd := m["end_seconds"].(float64)
	return !hasStart || !hasEnd || end >= start
}
