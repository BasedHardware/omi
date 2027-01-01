package devtail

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

func decodeSearch(in apix.Input, conversation, vector bool) (Search, *apix.Error) {
	q := Search{Limit: 10, Conversations: conversation, Vector: vector}
	raw, issues := apix.QueryString(in, "query")
	if issues != nil {
		return q, apix.Invalid(issues...)
	}
	q.Query = raw
	if raw == "" || !vector && utf8.RuneCountInString(raw) > 2000 {
		return q, Refuse(422, "Invalid query length")
	}
	if !vector && strings.TrimSpace(raw) == "" {
		return q, Refuse(400, "query must not be blank")
	}
	if len(in.Query("limit")) > 0 {
		n, bad := apix.QueryInt(in, "limit")
		if bad != nil {
			return q, apix.Invalid(bad...)
		}
		if n < 1 || n > 100 || !vector && !conversation && n > 20 {
			return q, Refuse(422, "Invalid limit")
		}
		q.Limit = n
	}
	if !conversation {
		q.Limit = min(q.Limit, 20)
		return q, nil
	}
	return window(in, q)
}
func window(in apix.Input, q Search) (Search, *apix.Error) {
	for name, dst := range map[string]**time.Time{"start_date": &q.Start, "end_date": &q.End} {
		if v := in.Query(name); len(v) > 0 {
			t, err := parseDate(v[len(v)-1])
			if err != nil {
				return q, Refuse(422, "Invalid datetime")
			}
			t = t.UTC()
			*dst = &t
		}
	}
	if q.Start != nil && q.End != nil && q.Start.After(*q.End) {
		return q, Refuse(400, "start_date must be on or before end_date")
	}
	return q, nil
}

func decodeChange(in apix.Input, w Change) (Change, *apix.Error) {
	if w.Method == remove {
		return w, nil
	}
	if w.Progress {
		v, issues := apix.QueryString(in, "current_value")
		if issues != nil {
			return w, apix.Invalid(issues...)
		}
		n, err := strconv.ParseFloat(v, 64)
		if err != nil || math.IsNaN(n) || math.IsInf(n, 0) {
			return w, Refuse(422, "Invalid current_value")
		}
		w.Rows = []Document{{"current_value": n}}
		return w, nil
	}
	return decodeRows(in, w)
}
func decodeRows(in apix.Input, w Change) (Change, *apix.Error) {
	var body Document
	if err := json.Unmarshal(in.Body, &body); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return w, apix.BadJSON(max(0, syntax.Offset-1))
		}
		return w, Refuse(422, "Invalid request body")
	}
	rows := []any{body}
	if w.Batch {
		var ok bool
		rows, ok = body[w.Resource].([]any)
		if !ok || len(rows) > 50 || w.Resource == "memories" && len(rows) > 25 {
			return w, Refuse(422, "Invalid batch")
		}
	}
	for _, raw := range rows {
		d, ok := raw.(Document)
		if !ok || d == nil {
			return w, Refuse(422, "Object required")
		}
		row, bad := validate(w, d)
		if bad != nil {
			return w, bad
		}
		w.Rows = append(w.Rows, row)
	}
	return w, nil
}

func schema(w Change) string {
	switch w.Resource {
	case "keys":
		return "name scopes"
	case "action_items":
		return "description completed due_at"
	case "memories":
		return "content category visibility tags"
	case "conversations":
		return "title discarded"
	default:
		fields := "title desired_outcome why_it_matters success_criteria horizon_at target_value current_value min_value max_value unit"
		if w.Method == post {
			fields += " goal_type"
		}
		return fields
	}
}

func validate(w Change, body Document) (Document, *apix.Error) {
	if w.Resource == "keys" {
		return keyFields(body)
	}
	row := Document{}
	fields := strings.Fields(schema(w))
	for _, name := range fields {
		raw, present := body[name]
		if !present {
			continue
		}
		if raw == nil {
			if bad := clearField(w, row, name); bad != nil {
				return nil, bad
			}
			continue
		}
		value, ok := field(name, raw, w.Method == post)
		if !ok {
			return nil, Refuse(422, "Invalid "+name)
		}
		row[name] = value
	}
	if w.Method == post && row[fields[0]] == nil {
		return nil, Refuse(422, fields[0]+" cannot be empty")
	}
	if len(row) == 0 {
		return nil, Refuse(422, "At least one field must be provided")
	}
	return row, nil
}

func field(name string, v any, create bool) (any, bool) {
	switch name {
	case "completed", "discarded":
		b, ok := v.(bool)
		return b, ok
	case "target_value", "current_value", "min_value", "max_value":
		n, ok := v.(float64)
		return n, ok
	case "due_at", "horizon_at":
		t, err := parseDate(str(v))
		return t.UTC(), err == nil
	case "tags", "success_criteria":
		items, ok := stringsOnly(v)
		return items, ok && (name != "success_criteria" || len(items) <= 20)
	}
	s, ok := v.(string)
	if !ok {
		return "", false
	}
	n := utf8.RuneCountInString(s)
	switch name {
	case "description", "title", "content":
		return strings.TrimSpace(s), n <= 500 && strings.TrimSpace(s) != ""
	case "visibility":
		return s, s == "private" || s == "public"
	case "category":
		return s, slices.Contains(strings.Fields("interesting system manual workflow core hobbies lifestyle interests habits work skills learnings other auto"), s)
	case "goal_type":
		return s, s == "boolean" || s == "scale" || s == "numeric"
	case "desired_outcome":
		return strings.TrimSpace(s), n <= 2000 && (create || strings.TrimSpace(s) != "")
	case "why_it_matters":
		return s, n <= 2000
	default:
		return s, true
	}
}

func str(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func stringsOnly(v any) ([]string, bool) {
	list, ok := v.([]any)
	out := make([]string, 0, len(list))
	for _, item := range list {
		s, valid := item.(string)
		if !valid {
			return nil, false
		}
		out = append(out, s)
	}
	return out, ok
}

var rawKey = regexp.MustCompile("omi_(mcp|dev)_[0-9a-f]{32}")

func keyFields(d Document) (Document, *apix.Error) {
	name := strings.TrimSpace(str(d["name"]))
	if name == "" {
		return nil, Refuse(422, "Key name cannot be empty")
	}
	scopes := strings.Fields("conversations:read memories:read action_items:read goals:read")
	if d["scopes"] != nil {
		var ok bool
		scopes, ok = stringsOnly(d["scopes"])
		if !ok {
			return nil, Refuse(422, "Invalid scopes")
		}
		allowed := strings.Fields("conversations:read conversations:write memories:read memories:write action_items:read action_items:write goals:read goals:write people:read profile:read screen_activity:read")
		for _, scope := range scopes {
			if !slices.Contains(allowed, scope) {
				return nil, Refuse(400, "Invalid scopes. Available: ['"+strings.Join(allowed, "', '")+"']")
			}
		}
		scopes = slices.DeleteFunc(allowed, func(k string) bool { return !slices.Contains(scopes, k) })
	}
	if rawKey.MatchString(name) {
		return nil, Refuse(422, "API key name must not contain a raw API key")
	}
	return Document{"name": name, "scopes": scopes}, nil
}

func clearField(w Change, row Document, name string) *apix.Error {
	if w.Resource == "goals" && w.Method == patch && slices.Contains([]string{"title", "desired_outcome", "success_criteria", "target_value", "current_value"}, name) {
		return Refuse(422, "Cannot clear "+name)
	}
	if name == "due_at" || w.Resource == "goals" && w.Method == patch {
		row[name] = nil
		return nil
	}
	if w.Method == post && slices.Contains([]string{"completed", "visibility", "tags", "success_criteria"}, name) {
		return Refuse(422, "Invalid "+name)
	}
	return nil
}

const (
	post   = "POST"
	patch  = "PATCH"
	remove = "DELETE"
)

func parseDate(raw string) (time.Time, error) {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05Z07:00", "2006-01-02 15:04:05"} {
		if t, err := time.Parse(layout, raw); err == nil {
			return t.UTC(), nil
		}
	}
	return time.Parse(time.DateOnly, raw)
}

func creationFields(d Document, mcp bool, defaults, supported []string) (Document, *apix.Error) {
	var issues []apix.Issue
	if name, ok := d["name"]; !ok {
		issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", "name"}, Msg: "Field required", Input: d})
	} else if _, valid := name.(string); !valid {
		issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", "name"}, Msg: "Input should be a valid string", Input: name})
	}
	if d["scopes"] != nil {
		list, ok := d["scopes"].([]any)
		if !ok {
			issues = append(issues, apix.Issue{Type: "list_type", Loc: []any{"body", "scopes"}, Msg: "Input should be a valid list", Input: d["scopes"]})
		}
		for i, v := range list {
			if _, valid := v.(string); !valid {
				issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", "scopes", i}, Msg: "Input should be a valid string", Input: v})
			}
		}
	}
	var ttl int64
	if mcp && d["unclaimed_ttl_seconds"] != nil {
		var issue *apix.Issue
		ttl, issue = keyTTL(d["unclaimed_ttl_seconds"])
		if issue != nil {
			issues = append(issues, *issue)
		}
	}
	if len(issues) > 0 {
		return nil, apix.Invalid(issues...)
	}
	if !mcp {
		return keyFields(d)
	}
	return mcpFields(d, defaults, supported, ttl)
}

func keyTTL(v any) (int64, *apix.Issue) {
	issue := &apix.Issue{Type: "int_type", Loc: []any{"body", "unclaimed_ttl_seconds"}, Msg: "Input should be a valid integer", Input: v}
	switch n := v.(type) {
	case bool:
		if n {
			return 1, nil
		}
		return 0, nil
	case json.Number:
		f, err := n.Float64()
		if err == nil && math.Trunc(f) == f {
			return int64(f), nil
		}
		issue.Type, issue.Msg = "int_from_float", "Input should be a valid integer, got a number with a fractional part"
	case string:
		i, err := strconv.ParseInt(regexp.MustCompile(`[.]0+$`).ReplaceAllString(strings.TrimSpace(n), ""), 10, 64)
		if err == nil {
			return i, nil
		}
		issue.Type, issue.Msg = "int_parsing", "Input should be a valid integer, unable to parse string as an integer"
	}
	return 0, issue
}

func mcpFields(d Document, defaults, supported []string, ttl int64) (Document, *apix.Error) {
	name := strings.TrimSpace(str(d["name"]))
	if name == "" {
		return nil, Refuse(422, "Key name cannot be empty")
	}
	fields := Document{"name": name}
	scopes := slices.Clone(defaults)
	if d["scopes"] != nil {
		requested, _ := stringsOnly(d["scopes"])
		scopes = slices.DeleteFunc(slices.Clone(supported), func(k string) bool { return !slices.Contains(requested, k) })
		if len(requested) == 0 || slices.ContainsFunc(requested, func(k string) bool { return !slices.Contains(supported, k) }) {
			return nil, Refuse(400, "Invalid scopes. Available: ['"+strings.Join(supported, "', '")+"']")
		}
		fields["explicit_scopes"] = true
	}
	if rawKey.MatchString(name) {
		return nil, Refuse(422, "API key name must not contain a raw API key")
	}
	if d["unclaimed_ttl_seconds"] != nil {
		if ttl < 300 || ttl > 86400 {
			return nil, Refuse(422, "unclaimed_ttl_seconds must be between 300 and 86400")
		}
		fields["unclaimed_ttl_seconds"] = ttl
	}
	slices.Sort(scopes)
	fields["scopes"] = scopes
	return fields, nil
}
