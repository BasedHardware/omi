package goalstore

import (
	"fmt"
	"maps"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
)

func text(v any) string {
	if v == nil || v == false {
		return ""
	}
	if s, ok := v.(string); ok {
		return s
	}
	return fmt.Sprint(v)
}

func number(v any, fallback float64) float64 {
	if n, ok := goals.Number(v); ok {
		return n
	}
	return fallback
}

func integer(v any) int64 {
	switch n := v.(type) {
	case int64:
		return n
	case string:
		i, err := strconv.ParseInt(n, 10, 64)
		if err != nil {
			return 0
		}
		return i
	default:
		return int64(number(v, 0))
	}
}

func stamp(raw any, fallback time.Time) time.Time {
	if t, ok := goals.DateTime(raw); ok {
		return t
	}
	return fallback
}

func ended(status any) bool { return status == "achieved" || status == "abandoned" }

func truth(v any) bool {
	switch n := v.(type) {
	case nil:
		return false
	case bool:
		return n
	case string:
		return n != ""
	case int64:
		return n != 0
	case float64:
		return n != 0
	default:
		return true
	}
}

func storedMetric(data goals.Document) goals.Document {
	if m, ok := data["metric"].(goals.Document); ok {
		value, _ := goals.Metric(m)
		return value
	}
	if data["target_value"] == nil && data["goal_type"] == nil {
		return nil
	}
	return goals.LegacyMetric(data)
}

func aliases(data, metric goals.Document) {
	if metric == nil {
		return
	}
	data["goal_type"] = metric["type"]
	data["current_value"] = metric["current"]
	data["target_value"] = metric["target"]
	data["min_value"] = number(metric["min"], 0)
	data["max_value"] = number(metric["max"], max(number(metric["target"], 0), 10))
	data["unit"] = metric["unit"]
}

func normalized(id string, data goals.Document) goals.Document {
	g := maps.Clone(data)
	g["id"], g["goal_id"] = id, id
	status := text(g["status"])
	switch status {
	case "background", "focused", "paused", "achieved", "abandoned":
	default:
		status = "background"
		if active, exists := g["is_active"]; exists && !truth(active) {
			status = "abandoned"
		}
	}
	g["status"], g["is_active"] = status, !ended(status)
	if status != "focused" {
		g["focus_rank"] = nil
	} else {
		g["focus_rank"] = data["focus_rank"]
	}
	g["title"] = text(g["title"])
	g["desired_outcome"] = text(g["desired_outcome"])
	if g["desired_outcome"] == "" {
		g["desired_outcome"] = g["title"]
	}
	g["why_it_matters"] = data["why_it_matters"]
	if g["success_criteria"] == nil {
		g["success_criteria"] = []any{}
	}
	switch g["source"] {
	case "user", "ai_suggested", "imported":
	default:
		g["source"] = "imported"
	}
	g["latest_progress_sequence"] = integer(g["latest_progress_sequence"])
	g["metric"] = nil
	if m := storedMetric(data); m != nil {
		g["metric"] = m
		aliases(g, m)
	}
	return g
}

func fields(data goals.Document, keys ...string) goals.Document {
	out := make(goals.Document, len(keys))
	for _, key := range keys {
		out[key] = data[key]
	}
	return out
}

func goalWire(g goals.Document, now time.Time) goals.Document {
	out := fields(g, "id", "goal_id", "title", "desired_outcome", "why_it_matters", "success_criteria", "horizon_at",
		"status", "focus_rank", "metric", "source", "created_at", "updated_at", "ended_at", "latest_progress_sequence",
		"goal_type", "target_value", "current_value", "min_value", "max_value", "unit", "is_active", "advice")
	updated := stamp(g["updated_at"], now)
	out["updated_at"] = updated
	out["created_at"] = stamp(g["created_at"], updated)
	if text(out["goal_type"]) == "" {
		out["goal_type"] = "scale"
	}
	for _, key := range []string{"target_value", "current_value", "min_value"} {
		out[key] = number(out[key], 0)
	}
	out["max_value"] = number(out["max_value"], 10)
	return out
}

func goalResponse(g goals.Document, now time.Time) goals.Document {
	out := goalWire(g, now)
	// The Python goal routes expose the enum name in this released field.
	// The canonical detail projection exposes the plain value.
	if out["metric"] != nil {
		out["goal_type"] = "GoalType." + text(out["goal_type"])
	}
	return out
}

func eventWire(event goals.Document) goals.Document {
	out := fields(event, "event_id", "goal_id", "sequence", "kind", "summary", "evidence_refs", "metric", "created_at")
	refs, ok := event["evidence_refs"].([]any)
	if !ok {
		refs = nil
	}
	wire := make([]any, 0, len(refs))
	for _, v := range refs {
		if m, ok := v.(goals.Document); ok {
			wire = append(wire, fields(m, "kind", "id", "scope", "device_id", "version", "excerpt_hash", "transcript_segment_ids", "start_seconds", "end_seconds"))
		}
	}
	out["evidence_refs"] = wire
	if m, ok := goals.Metric(event["metric"]); ok {
		out["metric"] = m
	}
	return out
}
