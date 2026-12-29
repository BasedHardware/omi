package developer

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// GoalStore also supports the legacy progress event and edits.
type GoalStore interface {
	GoalReads
	WriteGoal(context.Context, apix.Call, string, string, Document) (Document, error)
}

// Goals shares admission across the read and write routes.
func Goals(store GoalStore, limits RateBucket, fences Fences) apix.Unit {
	p := Ports{Goals: store, Limits: limits, Fences: fences}
	routes := goalRoutes(p)
	policy := keyPolicy(apix.DomainActionItems, "goals:write", bucket("goals_write", 120))
	for _, spec := range []struct{ suffix, op string }{
		{"/{goal_id}", "patch"}, {"/{goal_id}/progress", "progress"},
	} {
		route := readRoute(p, userPath+"goals"+spec.suffix, policy, func(in apix.Input) (Document, *apix.Error) {
			return goalFields(in, spec.op)
		}, func(ctx context.Context, call apix.Call, args Document) (apix.Output, error) {
			id, ok := args["id"].(string)
			if !ok {
				return apix.Output{}, badRequest("Missing goal ID")
			}
			delete(args, "id")
			row, err := store.WriteGoal(ctx, call, spec.op, id, args)
			// The Python developer router does not translate stored-goal or
			// merged-metric validation errors into a JSON refusal.
			if e, ok := errors.AsType[*apix.Error](err); ok && e.Status == 500 && e.Reason == apix.ReasonInvalidRequest {
				return apix.Output{Status: 500, Reason: ReasonUnavailable, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}, nil
			}
			return fromRead(goal(row), err)
		})
		route.Method = "PATCH"
		if spec.op == "patch" {
			route.Policy.Headers = []string{"Content-Type"}
			route.Policy.JSONBody = true
			route.Policy.MaxBodyBytes = 1 << 20
		}
		routes = append(routes, route)
	}
	return apix.Unit{Name: "developer-goals", Reasons: Reasons(), Routes: routes}
}

func goalFields(in apix.Input, op string) (Document, *apix.Error) {
	fields := Document{"id": in.Path("goal_id")}
	q := query{in: in}
	if op == "progress" {
		raw := q.text("current_value")
		if raw == nil {
			return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"query", "current_value"}, Msg: "Field required"})
		}
		fields["current_value"] = q.goalNumber("query", "current_value", *raw)
		return fields, q.err()
	}
	body, bad := bodyObject(in)
	if bad != nil {
		return nil, bad
	}
	for _, k := range []string{"title", "desired_outcome", "why_it_matters", "success_criteria", "horizon_at", "target_value", "current_value", "min_value", "max_value", "unit"} {
		v, ok := body[k]
		if !ok {
			continue
		}
		fields[k] = q.goalValue(k, v)
	}
	if bad := q.err(); bad != nil {
		return nil, bad
	}
	if len(fields) == 1 {
		return nil, unprocessable("At least one field must be provided")
	}
	return fields, nil
}

func bodyObject(in apix.Input) (Document, *apix.Error) {
	data := in.Body
	var value any
	media, _, _ := strings.Cut(strings.ToLower(in.Header("Content-Type")), ";")
	media = strings.TrimSpace(media)
	if len(data) > 0 && media != "application/json" && !strings.HasSuffix(media, "+json") {
		value = string(data)
	} else if len(data) > 0 {
		if err := json.Unmarshal(data, &value); err != nil {
			if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
				return nil, apix.BadJSON(max(0, syntax.Offset-1))
			}
			return nil, apix.BadJSON(0)
		}
	}
	if value == nil {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	obj, ok := value.(Document)
	if !ok {
		return nil, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: value})
	}
	return obj, nil
}

func unprocessable(msg string) *apix.Error {
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: msg}
}

func (q *query) goalNumber(where, key string, v any) float64 {
	if n, ok := v.(float64); ok {
		return n
	}
	if flag, ok := v.(bool); ok {
		if flag {
			return 1
		}
		return 0
	}
	raw, ok := v.(string)
	n, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	issue := apix.Issue{Loc: []any{where, key}, Input: v}
	switch {
	case !ok:
		issue.Type, issue.Msg = "float_type", "Input should be a valid number"
	case err != nil:
		issue.Type, issue.Msg = "float_parsing", "Input should be a valid number, unable to parse string as a number"
	case math.IsInf(n, 0) || math.IsNaN(n):
		issue.Type, issue.Msg = "finite_number", "Input should be a finite number"
	default:
		return n
	}
	q.add(issue, nil)
	return 0
}

func (q *query) goalValue(k string, v any) any {
	add := func(kind, msg string, ctx Document) {
		q.add(apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg, Input: v}, ctx)
	}

	if v == nil {
		return q.nullGoalValue(k, v)
	}
	switch k {
	case "success_criteria":
		list, ok := v.([]any)
		if !ok {
			add("list_type", "Input should be a valid list", nil)
			return nil
		}
		if len(list) > 20 {
			add("too_long", fmt.Sprintf("List should have at most 20 items after validation, not %d", len(list)), Document{"field_type": "List", "max_length": 20, "actual_length": len(list)})
		}
		for i, x := range list {
			if _, ok := x.(string); !ok {
				q.add(apix.Issue{Type: "string_type", Loc: []any{"body", k, i}, Input: x, Msg: "Input should be a valid string"}, nil)
			}
		}
		return list
	case "current_value", "target_value", "min_value", "max_value":
		return q.goalNumber("body", k, v)
	case "horizon_at":
		s, isString := v.(string)
		if n, ok := v.(float64); ok {
			s = strconv.FormatFloat(n, 'f', -1, 64)
		} else if !isString {
			add("datetime_type", "Input should be a valid datetime", nil)
			return nil
		}
		t, ok := parseInstant(s)
		if !ok {
			reason := dateReason(s)
			add("datetime_from_date_parsing", "Input should be a valid datetime or date, "+reason, Document{"error": reason})
		}
		return t.UTC()
	default:
		return q.goalText(k, v)
	}
}

func (q *query) nullGoalValue(k string, v any) any {
	add := func(kind, msg string, ctx Document) {
		q.add(apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg, Input: v}, ctx)
	}
	invalid := func(msg string) { add("value_error", "Value error, "+msg, Document{"error": Document{}}) }

	switch k {
	case "title", "desired_outcome":
		invalid("required goal text cannot be null or blank")
	case "success_criteria":
		invalid("success_criteria cannot be null; use an empty list to clear it")
	case "target_value", "current_value":
		invalid("metric value cannot be null")
	}
	return nil
}

func (q *query) goalText(k string, v any) any {
	add := func(kind, msg string, ctx Document) {
		q.add(apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg, Input: v}, ctx)
	}
	invalid := func(msg string) { add("value_error", "Value error, "+msg, Document{"error": Document{}}) }
	s, ok := v.(string)

	if !ok {
		add("string_type", "Input should be a valid string", nil)
		return nil
	}
	limit := 2000
	if k == "title" {
		limit = 500
	}
	switch {
	case k == "title" && s == "":
		add("string_too_short", "String should have at least 1 character", Document{"min_length": 1})
	case k != "unit" && utf8.RuneCountInString(s) > limit:
		add("string_too_long", fmt.Sprintf("String should have at most %d characters", limit), Document{"max_length": limit})
	case k == "title" || k == "desired_outcome":
		s = strings.TrimSpace(s)
		if s == "" {
			invalid("required goal text cannot be null or blank")
		}
	}
	return s
}

func parseInstant(s string) (time.Time, bool) {
	if n, err := strconv.ParseFloat(s, 64); err == nil && strings.Trim(s, "0123456789+-.") == "" {
		if math.Abs(n) > 2e10 {
			n /= 1000
		}
		sec, frac := math.Modf(n)
		at := time.Unix(int64(sec), int64(math.Round(frac*1e6))*1000).UTC()
		return at, at.Year() > 0 && at.Year() <= 9999
	}
	if len(s) > 10 && strings.ContainsAny(s[10:11], " t_") {
		s = s[:10] + "T" + s[11:]
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if at, err := time.Parse(layout, s); err == nil && at.Year() > 0 {
			return at.Truncate(time.Microsecond), true
		}
	}
	return time.Time{}, false
}

func dateReason(s string) string {
	switch {
	case len(s) < 10:
		return "input is too short"
	case strings.Trim(s[:4], "0123456789") != "":
		return "invalid character in year"
	case s[4] != '-' || s[7] != '-':
		return "invalid date separator, expected `-`"
	case strings.Trim(s[5:7], "0123456789") != "":
		return "invalid character in month"
	case strings.Trim(s[8:10], "0123456789") != "":
		return "invalid character in day"
	case s[5:7] < "01" || s[5:7] > "12":
		return "month value is outside expected range of 1-12"
	}
	if _, err := time.Parse(time.DateOnly, s[:10]); err != nil {
		return "day value is outside expected range"
	}
	return "unexpected extra characters at the end of the input"
}
