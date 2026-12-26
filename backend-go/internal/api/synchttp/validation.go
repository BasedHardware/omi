package synchttp

import (
	"encoding/json"
	"errors"
	"fmt"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// model collects FastAPI-style field errors, including nested list indices.
type model struct {
	data   fields
	issues []fields
}

func bodyModel(data []byte) (model, output) {
	var m model
	if len(data) == 0 {
		return m, reply(422, fields{"detail": apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"}).Detail})
	}
	if err := json.Unmarshal(data, &m.data); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return m, reply(422, fields{"detail": apix.BadJSON(max(0, syntax.Offset-1)).Detail})
		}
		m.problem([]any{"body"}, "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", json.RawMessage(data), nil)
		return m, m.result()
	}
	return m, output{}
}

func (m *model) problem(loc []any, kind, msg string, input any, ctx fields) {
	issue := fields{"type": kind, "loc": loc, "msg": msg, "input": input}
	if ctx != nil {
		issue["ctx"] = ctx
	}
	m.issues = append(m.issues, issue)
}

func (m *model) result() output {
	if len(m.issues) == 0 {
		return output{}
	}
	return reply(422, fields{"detail": m.issues})
}

func (m *model) text(row fields, key string, limit int, pattern string, path ...any) string {
	path = append(path, key)
	loc := path
	input, exists := row[key]
	s, ok := input.(string)
	switch {
	case !exists:
		m.problem(loc, "missing", "Field required", row, nil)
	case !ok:
		m.problem(loc, "string_type", "Input should be a valid string", input, nil)
	case limit > 0 && s == "":
		m.problem(loc, "string_too_short", "String should have at least 1 character", s, fields{"min_length": 1})
	case limit > 0 && utf8.RuneCountInString(s) > limit:
		m.problem(loc, "string_too_long", fmt.Sprintf("String should have at most %d characters", limit), s, fields{"max_length": limit})
	case pattern != "" && !matches(pattern, s):
		m.problem(loc, "string_pattern_mismatch", "String should match pattern '"+pattern+"'", s, fields{"pattern": pattern})
	}
	return s
}

func (m *model) list(key string, limit int) []any {
	loc := []any{"body", key}
	value, exists := m.data[key]
	items, ok := value.([]any)
	switch {
	case !exists:
		m.problem(loc, "missing", "Field required", m.data, nil)
	case !ok:
		m.problem(loc, "list_type", "Input should be a valid list", value, nil)
	case len(items) == 0:
		m.problem(loc, "too_short", "List should have at least 1 item after validation, not 0", value, fields{"field_type": "List", "min_length": 1, "actual_length": 0})
	case len(items) > limit:
		m.problem(loc, "too_long", fmt.Sprintf("List should have at most %d items after validation, not %d", limit, len(items)), value, fields{"field_type": "List", "max_length": limit, "actual_length": len(items)})
		return nil
	}
	return items
}

func manifestFields(data []byte) (Probe, output) {
	m, o := bodyModel(data)
	if o.Status != 0 {
		return Probe{}, o
	}
	q := Probe{Conversation: m.text(m.data, "conversation_id", 128, "", "body")}
	for i, item := range m.list("files", 20) {
		row, ok := item.(map[string]any)
		if !ok {
			m.problem([]any{"body", "files", i}, "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", item, nil)
			continue
		}
		q.Files = append(q.Files, Claim{
			Name:   m.text(row, "name", 255, "", "body", "files", i),
			SHA256: m.text(row, "sha256", 0, "^[0-9a-fA-F]{64}$", "body", "files", i),
		})
	}
	return q, m.result()
}

func waitFields(data []byte) ([]string, bool, output) {
	m, o := bodyModel(data)
	if o.Status != 0 {
		return nil, false, o
	}
	var ids []string
	for i, v := range m.list("job_ids", 16) {
		id, ok := v.(string)
		loc := []any{"body", "job_ids", i}
		switch {
		case !ok:
			m.problem(loc, "string_type", "Input should be a valid string", v, nil)
		case id == "":
			m.problem(loc, "string_too_short", "String should have at least 1 character", v, fields{"min_length": 1})
		case len(id) > 128:
			m.problem(loc, "string_too_long", "String should have at most 128 characters", v, fields{"max_length": 128})
		case !matches("^[a-zA-Z0-9_-]+$", id):
			m.problem(loc, "string_pattern_mismatch", "String should match pattern '^[a-zA-Z0-9_-]+$'", v, fields{"pattern": "^[a-zA-Z0-9_-]+$"})
		default:
			ids = append(ids, id)
		}
	}
	polls, ok := m.data["polls_waiting_jobs"].(bool)
	if _, exists := m.data["polls_waiting_jobs"]; exists && !ok {
		m.problem([]any{"body", "polls_waiting_jobs"}, "bool_type", "Input should be a valid boolean", m.data["polls_waiting_jobs"], nil)
	}
	return ids, polls, m.result()
}

func (m *model) positive(key string) float64 {
	raw, exists := m.data[key]
	v, ok := raw.(float64)
	loc := []any{"body", key}
	switch {
	case !exists:
		m.problem(loc, "missing", "Field required", m.data, nil)
	case !ok:
		m.problem(loc, "float_type", "Input should be a valid number", raw, nil)
	case v <= 0:
		m.problem(loc, "greater_than", "Input should be greater than 0", raw, fields{"gt": 0})
	}
	return v
}

func (m *model) pending() int64 {
	const key = "pending_wals"
	raw, exists := m.data[key]
	v, ok := raw.(float64)
	loc := []any{"body", key}
	switch {
	case !exists:
		m.problem(loc, "missing", "Field required", m.data, nil)
	case !ok:
		m.problem(loc, "int_type", "Input should be a valid integer", raw, nil)
	case v < 0:
		m.problem(loc, "greater_than_equal", "Input should be greater than or equal to 0", raw, fields{"ge": 0})
	case v > 100000:
		m.problem(loc, "less_than_equal", "Input should be less than or equal to 100000", raw, fields{"le": 100000})
	case v != float64(int64(v)):
		m.problem(loc, "int_from_float", "Input should be a valid integer, got a number with a fractional part", raw, nil)
	}
	return int64(v)
}
