package goals

import (
	"encoding/json"
	"errors"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func issue(kind, where, name string, value any) *apix.Error {
	loc := []any{where}
	if name != "" {
		loc = append(loc, name)
	}
	return apix.Invalid(apix.Issue{Type: kind, Loc: loc, Msg: "Invalid value", Input: value})
}

func query(in apix.Input, key string) (string, bool) {
	values := in.Query(key)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

func decodeRead(in apix.Input, op Query) (Read, *apix.Error) {
	r := Read{Operation: op, ID: in.Path("goal_id")}
	if r.ID != "" && strings.Contains(r.ID, "/") {
		return r, Refuse(404, NotFound, "Goal not found")
	}
	switch op {
	case Get:
		if r.ID == "advice" || r.ID == "suggest" {
			return r, Refuse(404, NotFound, "Goal not found")
		}
	case List:
		ended, err := parseEnded(in)
		r.IncludeEnded = ended
		return r, err
	case History, Events:
		key, maximum := "days", 365
		r.Limit = 30
		if op == Events {
			key, maximum = "limit", 500
			r.Limit = 100
		}
		limit, err := parseLimit(in, key, r.Limit, maximum)
		r.Limit = limit
		return r, err
	case DailyScore, Scores:
		if v, ok := query(in, "date"); ok {
			r.Date = v
			return r, validateScoreDate(v)
		}
	case Current, Detail:
	}
	return r, nil
}

func validateScoreDate(value string) *apix.Error {
	matched, err := regexp.MatchString(`^\d{4}-\d{2}-\d{2}$`, value)
	if err != nil || !matched {
		return issue("string_pattern_mismatch", "query", "date", value)
	}
	if _, err := time.Parse(time.DateOnly, value); err != nil || strings.HasPrefix(value, "0000") {
		return Refuse(422, Validation, "Invalid date: expected a real YYYY-MM-DD date")
	}
	return nil
}

func parseEnded(in apix.Input) (bool, *apix.Error) {
	v, set := query(in, "include_ended")
	if !set {
		return false, nil
	}
	switch strings.ToLower(v) {
	case "true", "1", "on", "yes", "y", "t":
		return true, nil
	case "false", "0", "off", "no", "n", "f":
		return false, nil
	default:
		return false, apix.Invalid(apix.Issue{Type: "bool_parsing", Loc: []any{"query", "include_ended"}, Msg: "Input should be a valid boolean, unable to interpret input", Input: v})
	}
}

func parseLimit(in apix.Input, key string, fallback, maximum int) (int, *apix.Error) {
	v, ok := query(in, key)
	if !ok {
		return fallback, nil
	}
	value := strings.TrimSpace(v)
	if whole, fraction, ok := strings.Cut(value, "."); ok && fraction != "" && strings.Trim(fraction, "0") == "" {
		value = whole
	}
	n, err := strconv.Atoi(value)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return 0, apix.Invalid(apix.Issue{Type: "int_parsing", Loc: []any{"query", key}, Msg: "Input should be a valid integer, unable to parse string as an integer", Input: v})
	}
	if n < 1 || n > maximum {
		kind, bound, msg, limit := "less_than_equal", "le", "Input should be less than or equal to ", maximum
		if n < 1 {
			kind, bound, msg, limit = "greater_than_equal", "ge", "Input should be greater than or equal to ", 1
		}
		return 0, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: []any{map[string]any{
			"loc": []string{"query", key}, "input": v, "type": kind, "msg": msg + strconv.Itoa(limit), "ctx": map[string]int{bound: limit},
		}}}
	}
	return n, nil
}

func canonicalHeaders(in apix.Input) (string, int64, *apix.Error) {
	key := in.Header("Idempotency-Key")
	if key == "" {
		return "", 0, issue("missing", "header", "Idempotency-Key", nil)
	}
	if utf8.RuneCountInString(key) > 256 {
		return "", 0, issue("string_too_long", "header", "Idempotency-Key", key)
	}
	raw := in.Header("X-Account-Generation")
	if raw == "" {
		return "", 0, issue("missing", "header", "X-Account-Generation", nil)
	}
	n, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64)
	if err != nil {
		return "", 0, issue("int_parsing", "header", "X-Account-Generation", raw)
	}
	if n < 0 {
		return "", 0, issue("greater_than_equal", "header", "X-Account-Generation", n)
	}
	return key, n, nil
}

func decodeBody(body []byte) (Document, *apix.Error) {
	if len(body) == 0 {
		return nil, issue("missing", "body", "", nil)
	}
	var fields Document
	if err := json.Unmarshal(body, &fields); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return nil, apix.BadJSON(max(0, syntax.Offset-1))
		}
		return nil, issue("model_attributes_type", "body", "", nil)
	}
	if fields == nil {
		return nil, issue("missing", "body", "", nil)
	}
	return fields, nil
}

func decodeWrite(in apix.Input, op Command, body, canonical bool) (Write, *apix.Error) {
	w := Write{Operation: op, ID: in.Path("goal_id"), Fields: Document{}}
	if strings.Contains(w.ID, "/") {
		return w, Refuse(404, NotFound, "Goal not found")
	}
	if canonical {
		key, generation, err := canonicalHeaders(in)
		if err != nil {
			return w, err
		}
		w.Key, w.Generation = key, generation
	}
	if body {
		fields, err := decodeBody(in.Body)
		if err != nil {
			return w, err
		}
		w.Fields = fields
	}
	switch op {
	case Create, Patch:
		return w, decodeGoal(w.Fields, op == Create)
	case Focus:
		return w, decodeFocus(w.Fields)
	case Lifecycle:
		return w, decodeLifecycle(w.Fields)
	case Append:
		return w, decodeEvent(w.Fields)
	case Progress:
		raw, exists := query(in, "current_value")
		if !exists {
			return w, issue("missing", "query", "current_value", nil)
		}
		n, ok := Number(raw)
		if !ok {
			return w, issue("float_parsing", "query", "current_value", raw)
		}
		w.Fields["current_value"] = n
	case Delete, Unfocus:
	}
	return w, nil
}

func rejectExtra(data Document, fields ...string) *apix.Error {
	var keys []string
	for key := range data {
		if !slices.Contains(fields, key) {
			keys = append(keys, key)
		}
	}
	if len(keys) == 0 {
		return nil
	}
	slices.Sort(keys)
	return issue("extra_forbidden", "body", keys[0], data[keys[0]])
}

// Number coerces a finite number from a request or stored field.
func Number(raw any) (float64, bool) {
	var n float64
	switch v := raw.(type) {
	case float64:
		n = v
	case int64:
		n = float64(v)
	case int:
		n = float64(v)
	case bool:
		if v {
			n = 1
		}
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		if err != nil {
			return 0, false
		}
		n = parsed
	default:
		return 0, false
	}
	return n, !math.IsNaN(n) && !math.IsInf(n, 0)
}

func enum(raw any, allowed ...string) bool {
	v, ok := raw.(string)
	return ok && slices.Contains(allowed, v)
}

func validString(raw any, minLen, maxLen int) bool {
	v, ok := raw.(string)
	n := utf8.RuneCountInString(v)
	return ok && n >= minLen && n <= maxLen
}

func decodeGoal(f Document, create bool) *apix.Error {
	fields := []string{"title", "desired_outcome", "why_it_matters", "success_criteria", "horizon_at", "metric", "target_value", "current_value", "min_value", "max_value", "unit"}
	if create {
		fields = append(fields, "status", "source", "goal_type", "description")
		if v, ok := f["description"]; ok && f["desired_outcome"] == nil {
			f["desired_outcome"] = v
		}
		delete(f, "description")
	} else {
		fields = append(fields, "clear_metric")
	}
	if err := rejectExtra(f, fields...); err != nil {
		return err
	}
	if !create && len(f) == 0 {
		return Refuse(400, Validation, "No updates provided")
	}
	if err := decodeGoalText(f, create); err != nil {
		return err
	}
	if err := decodeGoalMetric(f, create); err != nil {
		return err
	}
	if raw := f["horizon_at"]; raw != nil {
		t, ok := DateTime(raw)
		if !ok {
			return issue("datetime_parsing", "body", "horizon_at", raw)
		}
		f["horizon_at"] = t
	}
	if raw, exists := f["clear_metric"]; exists {
		if _, ok := raw.(bool); !ok {
			return issue("bool_type", "body", "clear_metric", raw)
		}
	}
	if !create {
		return nil
	}
	return createDefaults(f)
}

func decodeGoalMetric(f Document, create bool) *apix.Error {
	for _, key := range []string{"target_value", "current_value", "min_value", "max_value"} {
		raw, set := f[key]
		if !set || (raw == nil && (create || key == "min_value" || key == "max_value")) {
			continue
		}
		n, ok := Number(raw)
		if !ok {
			return issue("float_type", "body", key, raw)
		}
		f[key] = n
	}
	if raw := f["metric"]; raw != nil {
		m, ok := Metric(raw)
		if !ok {
			return issue("value_error", "body", "metric", raw)
		}
		f["metric"] = m
	}
	return nil
}

func decodeGoalText(f Document, create bool) *apix.Error {
	if _, ok := f["title"]; create && !ok {
		return issue("missing", "body", "title", nil)
	}
	for _, spec := range []struct {
		key   string
		limit int
	}{{"title", 500}, {"desired_outcome", 2000}, {"why_it_matters", 2000}, {"unit", 64}} {
		raw, exists := f[spec.key]
		if !exists {
			continue
		}
		required := spec.key == "title" || (!create && spec.key == "desired_outcome")
		if raw == nil && !required {
			continue
		}
		if !validString(raw, 0, spec.limit) {
			return issue("string_type", "body", spec.key, raw)
		}
		if required {
			text, ok := raw.(string)
			if !ok {
				return issue("string_type", "body", spec.key, raw)
			}
			value := strings.TrimSpace(text)
			if value == "" {
				return issue("value_error", "body", "", f)
			}
			f[spec.key] = value
		}
	}
	return criteria(f, create)
}

func criteria(f Document, create bool) *apix.Error {
	if raw, exists := f["success_criteria"]; exists {
		list, ok := raw.([]any)
		if !ok || len(list) > 20 {
			return issue("list_type", "body", "success_criteria", raw)
		}
		clean := make([]any, 0, len(list))
		for _, item := range list {
			s, ok := item.(string)
			if !ok {
				return issue("string_type", "body", "success_criteria", item)
			}
			if create {
				s = strings.TrimSpace(s)
				if s == "" {
					continue
				}
			}
			clean = append(clean, s)
		}
		f["success_criteria"] = clean
	}
	return nil
}

func createDefaults(f Document) *apix.Error {
	for key, value := range f {
		if value == nil {
			delete(f, key)
		}
	}
	outcome, ok := f["desired_outcome"].(string)
	if ok && strings.TrimSpace(outcome) != "" {
		f["desired_outcome"] = strings.TrimSpace(outcome)
	} else {
		f["desired_outcome"] = f["title"]
	}
	for key, value := range (Document{"status": "background", "source": "user", "success_criteria": []any{}}) {
		if _, ok := f[key]; !ok {
			f[key] = value
		}
	}
	if !enum(f["status"], "background", "paused", "achieved", "abandoned") {
		return issue("value_error", "body", "status", f["status"])
	}
	switch f["source"] {
	case "ai":
		f["source"] = "ai_suggested"
	case "onboarding_step_flow", "onboarding_selected", "onboarding_typed":
		f["source"] = "user"
	}
	if !enum(f["source"], "user", "ai_suggested", "imported") {
		return issue("enum", "body", "source", f["source"])
	}
	if f["goal_type"] != nil && !enum(f["goal_type"], "boolean", "numeric", "scale") {
		return issue("enum", "body", "goal_type", f["goal_type"])
	}
	if f["metric"] == nil && (f["goal_type"] != nil || f["target_value"] != nil) {
		m := LegacyMetric(f)
		if m == nil {
			return issue("value_error", "body", "metric", f)
		}
		f["metric"] = m
	}
	return nil
}

func decodeFocus(f Document) *apix.Error {
	if err := rejectExtra(f, "focus_rank", "replacement_goal_id"); err != nil {
		return err
	}
	if raw := f["focus_rank"]; raw != nil {
		n, ok := Number(raw)
		if !ok || n != math.Trunc(n) || n < 0 || n > 4 {
			return issue("value_error", "body", "focus_rank", raw)
		}
		f["focus_rank"] = int64(n)
	}
	if raw := f["replacement_goal_id"]; raw != nil && !stableID(raw) {
		return issue("string_pattern_mismatch", "body", "replacement_goal_id", raw)
	}
	for _, key := range []string{"focus_rank", "replacement_goal_id"} {
		if _, ok := f[key]; !ok {
			f[key] = nil
		}
	}
	return nil
}

func decodeLifecycle(f Document) *apix.Error {
	if err := rejectExtra(f, "status", "relationship_disposition"); err != nil {
		return err
	}
	if !enum(f["status"], "paused", "achieved", "abandoned") {
		return issue("value_error", "body", "status", f["status"])
	}
	if !enum(f["relationship_disposition"], "retain", "detach") {
		return issue("enum", "body", "relationship_disposition", f["relationship_disposition"])
	}
	return nil
}

func stableID(v any) bool {
	s, ok := v.(string)
	if !ok || len(s) > 128 {
		return false
	}
	matched, err := regexp.MatchString(`^[A-Za-z0-9][A-Za-z0-9._:-]*$`, s)
	return err == nil && matched
}

func decodeEvent(f Document) *apix.Error {
	if err := rejectExtra(f, "kind", "summary", "metric", "evidence_refs"); err != nil {
		return err
	}
	if !enum(f["kind"], "evidence", "metric_update", "milestone", "status_change") {
		return issue("enum", "body", "kind", f["kind"])
	}
	if !validString(f["summary"], 1, 1000) {
		return issue("string_type", "body", "summary", f["summary"])
	}
	if raw, ok := f["evidence_refs"]; ok {
		list, ok := raw.([]any)
		if !ok || len(list) > 50 {
			return issue("list_type", "body", "evidence_refs", raw)
		}
		for _, value := range list {
			if !evidence(value) {
				return issue("value_error", "body", "evidence_refs", value)
			}
		}
	} else {
		f["evidence_refs"] = []any{}
	}
	if raw := f["metric"]; raw != nil {
		m, ok := Metric(raw)
		if !ok {
			return issue("value_error", "body", "metric", raw)
		}
		f["metric"] = m
	} else {
		delete(f, "metric")
	}
	return nil
}
