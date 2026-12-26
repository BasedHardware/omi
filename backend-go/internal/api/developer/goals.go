package developer

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"

	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// GoalStore also supports the legacy progress event and soft deletion.
type GoalStore interface {
	GoalReads
	WriteGoal(context.Context, apix.Call, string, string, Document) (Document, error)
}

// Goals shares admission across the read and write routes.
func Goals(store GoalStore, limits RateBucket, fences Fences) apix.Unit {
	p := Ports{Goals: store, Limits: limits, Fences: fences}
	routes := goalRoutes(p)
	policy := keyPolicy(apix.DomainActionItems, "goals:write", bucket("goals_write", 120))
	for _, spec := range []struct{ method, suffix, op string }{
		{"POST", "", "goal-create"}, {"PATCH", "/{goal_id}", "patch"}, {"PATCH", "/{goal_id}/progress", "progress"}, {"DELETE", "/{goal_id}", "delete"},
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
			if spec.op == "delete" {
				return fromRead(Document{"success": true}, err)
			}
			return fromRead(goal(row), err)
		})
		route.Method = spec.method
		if spec.op == "goal-create" || spec.op == "patch" {
			route.Policy.MaxBodyBytes = 1 << 20
		}
		routes = append(routes, route)
	}
	return apix.Unit{Name: "developer-goals", Reasons: Reasons(), Routes: routes}
}

func goalFields(in apix.Input, op string) (Document, *apix.Error) {
	fields := Document{"id": in.Path("goal_id")}
	q := query{in: in}
	switch op {
	case "delete":
		return fields, nil
	case "progress":
		raw := q.text("current_value")
		if raw == nil {
			return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"query", "current_value"}, Msg: "Field required"})
		}
		fields["current_value"] = q.goalNumber("query", "current_value", *raw)
		return fields, q.err()
	}
	body, bad := bodyObject(in.Body)
	if bad != nil {
		return nil, bad
	}
	create := op == "goal-create"
	if create {
		fields["success_criteria"] = []any{}
		if _, ok := body["title"]; !ok {
			q.add(apix.Issue{Type: "missing", Loc: []any{"body", "title"}, Msg: "Field required", Input: body}, nil)
		}
	}
	for _, k := range []string{"title", "desired_outcome", "why_it_matters", "success_criteria", "horizon_at", "goal_type", "target_value", "current_value", "min_value", "max_value", "unit"} {
		v, ok := body[k]
		if !ok || !create && k == "goal_type" {
			continue
		}
		fields[k] = q.goalValue(k, v, create)
	}
	if bad := q.err(); bad != nil {
		return nil, bad
	}
	if !create && len(fields) == 1 {
		return nil, unprocessable("At least one field must be provided")
	}
	if create && fields["title"] == "" {
		return nil, unprocessable("title cannot be empty")
	}
	return fields, nil
}

func bodyObject(data []byte) (Document, *apix.Error) {
	var value any
	if len(data) > 0 {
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

func (q *query) goalValue(k string, v any, create bool) any {
	add := func(kind, msg string, ctx Document) {
		q.add(apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg, Input: v}, ctx)
	}

	if v == nil {
		return q.nullGoalValue(k, v, create)
	}
	s, isString := v.(string)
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
	case "goal_type":
		if !isString || s != "boolean" && s != "numeric" && s != "scale" {
			expected := "'boolean', 'scale' or 'numeric'"
			add("enum", "Input should be "+expected, Document{"expected": expected})
		}
	case "current_value", "target_value", "min_value", "max_value":
		return q.goalNumber("body", k, v)
	case "horizon_at":
		if n, ok := v.(float64); ok {
			s = strconv.FormatFloat(n, 'f', -1, 64)
		}
		t, ok := parseInstant(s)
		if !ok {
			reason := dateReason(s)
			add("datetime_from_date_parsing", "Input should be a valid datetime or date, "+reason, Document{"error": reason})
		}
		return t.UTC()
	default:
		return q.goalText(k, v, create)
	}
	return s
}

func (q *query) nullGoalValue(k string, v any, create bool) any {
	add := func(kind, msg string, ctx Document) {
		q.add(apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg, Input: v}, ctx)
	}
	invalid := func(msg string) { add("value_error", "Value error, "+msg, Document{"error": Document{}}) }

	if create {
		if k == "title" {
			add("string_type", "Input should be a valid string", nil)
		}
		if k == "success_criteria" {
			add("list_type", "Input should be a valid list", nil)
		}
	} else {
		switch k {
		case "title", "desired_outcome":
			invalid("required goal text cannot be null or blank")
		case "success_criteria":
			invalid("success_criteria cannot be null; use an empty list to clear it")
		case "target_value", "current_value":
			invalid("metric value cannot be null")
		}
	}
	return nil
}

func (q *query) goalText(k string, v any, create bool) any {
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
		if !create && s == "" {
			invalid("required goal text cannot be null or blank")
		}
	}
	return s
}
