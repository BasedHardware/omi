package goals

import (
	"math"
	"regexp"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decodeFocus(f Document) *apix.Error {
	if err := rejectExtra(f, "focus_rank", "replacement_goal_id"); err != nil {
		return err
	}
	if raw := f["focus_rank"]; raw != nil {
		n, ok := Number(raw)
		if !ok || n != math.Trunc(n) {
			return issue("value_error", "body", "focus_rank", raw)
		}
		if n < 0 {
			return apix.Invalid(apix.Issue{Type: "greater_than_equal", Loc: []any{"body", "focus_rank"}, Msg: "Input should be greater than or equal to 0", Context: Document{"ge": 0}, Input: raw})
		}
		if n > 4 {
			return apix.Invalid(apix.Issue{Type: "less_than_equal", Loc: []any{"body", "focus_rank"}, Msg: "Input should be less than or equal to 4", Context: Document{"le": 4}, Input: raw})
		}
		f["focus_rank"] = int64(n)
	}
	if raw := f["replacement_goal_id"]; raw != nil && !stableID(raw) {
		if text, ok := raw.(string); ok && utf8.RuneCountInString(text) > 128 {
			return tooLong("replacement_goal_id", text, 128)
		}
		if raw == "" {
			return issue("string_too_short", "body", "replacement_goal_id", raw)
		}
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
	if err := requiredFields(f, "status", "relationship_disposition"); err != nil {
		return err
	}
	if err := rejectExtra(f, "status", "relationship_disposition"); err != nil {
		return err
	}
	if !enum(f["status"], "paused", "achieved", "abandoned") {
		return issue("enum", "body", "status", f["status"])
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
	if err := requiredFields(f, "kind", "summary"); err != nil {
		return err
	}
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

func requiredFields(fields Document, keys ...string) *apix.Error {
	var issues []apix.Issue
	for _, key := range keys {
		if _, ok := fields[key]; !ok {
			issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", key}, Msg: "Field required", Input: fields})
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	return nil
}
