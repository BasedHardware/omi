package rules

import (
	"cmp"
	"fmt"
	"maps"
	"math"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// StoredGoal pairs the Firestore document ID with its unprojected fields.
type StoredGoal struct {
	ID     string
	Fields map[string]any
}

// NormalizeStoredGoals implements the projection for a stream already filtered by the store.
func NormalizeStoredGoals(rows []StoredGoal, includeInactive bool) []map[string]any {
	goals := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		goal, ok := normalizeGoal(row)
		if ok && (includeInactive || goal["is_active"] == true) {
			goals = append(goals, goal)
		}
	}
	sort.SliceStable(goals, func(i, j int) bool {
		return goalCreatedAt(goals[i]).After(goalCreatedAt(goals[j]))
	})
	return goals
}

func goalCreatedAt(goal map[string]any) time.Time {
	if at, ok := goal["created_at"].(time.Time); ok {
		return at
	}
	return time.Time{}
}

func normalizeGoal(row StoredGoal) (map[string]any, bool) {
	raw := row.Fields
	criteria := raw["success_criteria"]
	switch criteria.(type) {
	case nil:
		criteria = []any{}
	case []any, []string:
	default:
		return nil, false
	}
	status, valid := enumText(raw["status"], "background", "focused", "paused", "achieved", "abandoned")
	if !valid {
		return nil, false
	}
	source, valid := enumText(raw["source"], "user", "ai_suggested", "imported")
	if !valid {
		return nil, false
	}
	metric, valid := goalMetric(raw)
	if !valid {
		return nil, false
	}
	if status == "" {
		status = "background"
		if active, exists := raw["is_active"]; exists && !Truthy(active) {
			status = "abandoned"
		}
	}
	goal := maps.Clone(raw)
	goal["id"], goal["goal_id"] = row.ID, row.ID
	title := goalText(raw["title"])
	goal["title"] = title
	goal["desired_outcome"] = cmp.Or(goalText(raw["desired_outcome"]), title)
	goal["why_it_matters"], goal["success_criteria"] = raw["why_it_matters"], criteria
	goal["status"], goal["is_active"] = status, status != "achieved" && status != "abandoned"
	goal["focus_rank"] = nil
	if status == "focused" {
		goal["focus_rank"] = raw["focus_rank"]
	}
	goal["source"], goal["latest_progress_sequence"] = cmp.Or(source, "imported"), goalSequence(raw["latest_progress_sequence"])
	applyMetric(goal, metric)
	return goal, true
}

// Python set membership raises for a list or dict, but falls back for an unknown scalar.
func enumText(value any, allowed ...string) (string, bool) {
	switch v := value.(type) {
	case map[string]any, []any, []string:
		return "", false
	case string:
		if slices.Contains(allowed, v) {
			return v, true
		}
	}
	return "", true
}

func goalText(value any) string {
	if !Truthy(value) {
		return ""
	}
	if value == true {
		return "True"
	}
	return fmt.Sprint(value)
}

func goalSequence(value any) int64 {
	switch v := value.(type) {
	case string:
		if n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64); err == nil {
			return n
		}
		return 0
	case int64:
		return v
	default:
		n, _ := goalNumber(v)
		if n >= math.MinInt64 && n < math.MaxInt64 {
			return int64(n)
		}
		return 0
	}
}

func goalMetric(row map[string]any) (map[string]any, bool) {
	if explicit, ok := row["metric"].(map[string]any); ok {
		return validateMetric(explicit), true
	}
	if row["target_value"] == nil && row["goal_type"] == nil {
		return nil, true
	}
	kind, valid := enumText(row["goal_type"], "scale", "boolean", "numeric")
	if !valid {
		return nil, false
	}
	metric := map[string]any{
		"type": cmp.Or(kind, "scale"), "current": numberOr(row["current_value"], 0),
		"target": numberOr(row["target_value"], 0), "unit": row["unit"],
	}
	for field, fallback := range map[string]float64{"min": 0, "max": 10} {
		if raw := row[field+"_value"]; raw != nil {
			metric[field] = numberOr(raw, fallback)
		}
	}
	return validateMetric(metric), true
}

func validateMetric(raw map[string]any) map[string]any {
	typ, _ := enumText(raw["type"], "scale", "boolean", "numeric")
	if typ == "" || len(raw) > 6 {
		return nil
	}
	metric := map[string]any{"type": typ, "min": nil, "max": nil, "unit": nil}
	for key, field := range raw {
		switch key {
		case "type":
		case "unit":
			if !validUnit(field) {
				return nil
			}
			metric[key] = field
		case "current", "target", "min", "max":
			if field == nil && (key == "min" || key == "max") {
				continue
			}
			n, ok := goalNumber(field)
			if !ok || math.IsNaN(n) || math.IsInf(n, 0) {
				return nil
			}
			metric[key] = n
		default:
			return nil
		}
	}
	lo, hasLo := metric["min"].(float64)
	hi, hasHi := metric["max"].(float64)
	if metric["current"] == nil || metric["target"] == nil || hasLo && hasHi && lo > hi {
		return nil
	}
	return metric
}

func validUnit(value any) bool {
	unit, ok := value.(string)
	return value == nil || ok && utf8.RuneCountInString(unit) <= 64
}

func goalNumber(raw any) (float64, bool) {
	switch v := raw.(type) {
	case float64:
		return v, true
	case int64:
		return float64(v), true
	case int:
		return float64(v), true
	case string:
		n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return n, err == nil
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}

func numberOr(value any, fallback float64) float64 {
	if n, ok := goalNumber(value); ok {
		return n
	}
	return fallback
}

func applyMetric(goal, metric map[string]any) {
	goal["metric"] = nil
	if metric == nil {
		return
	}
	goal["metric"] = metric
	goal["goal_type"], goal["current_value"], goal["target_value"] = metric["type"], metric["current"], metric["target"]
	goal["min_value"] = numberOr(metric["min"], 0)
	goal["max_value"] = numberOr(metric["max"], max(numberOr(metric["target"], 0), 10))
	goal["unit"] = metric["unit"]
}

// GoalWire applies FastAPI's datetime encoding without projecting out storage fields.
func GoalWire(value any) any {
	switch v := value.(type) {
	case time.Time:
		// List[Dict[str, Any]] is serialized by Pydantic in JSON mode.
		return wireUTC(v)
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, field := range v {
			out[key] = GoalWire(field)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, field := range v {
			out[i] = GoalWire(field)
		}
		return out
	default:
		return v
	}
}
