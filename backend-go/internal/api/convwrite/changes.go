package convwrite

import (
	"bytes"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const taskItems = "action-items"
const removeItem = "remove"
const renameItem = "action-items/{action_item_idx}"

// Changes preserves index order, including repeated indexes.
type Changes struct {
	Events, Complete, Remove bool
	Indices                  []int
	Values                   []bool
	Old, Description         string
}

func decodeChanges(e Edit, action string, body []byte) (Edit, *apix.Error) {
	var v any
	if len(body) > 0 && json.Unmarshal(bytes.TrimPrefix(body, []byte{0xef, 0xbb, 0xbf}), &v) != nil {
		v = string(body)
	}
	if v == nil {
		return e, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var issues bodyIssues
	m := issues.object(v)
	ch := &Changes{Events: action == "events", Complete: action == taskItems, Remove: action == removeItem}
	if m != nil {
		switch action {
		case removeItem:
			issues.text(m, "description", 0)
			ch.Description = description(m, "description")
			if _, found := m["completed"]; !found {
				issues.add("missing", "Field required", m, nil, "completed")
			} else {
				issues.flag(m, "completed")
			}
		case renameItem:
			issues.text(m, "old_description", 0)
			issues.text(m, "description", 0)
			ch.Old = description(m, "old_description")
			ch.Description = description(m, "description")
		default:
			ch.parallel(m, &issues)
		}
	}
	if len(issues) != 0 {
		return e, apix.Invalid(issues...)
	}
	e.Changes = ch
	return e, nil
}

func (s *bodyIssues) array(m map[string]any, key string) []any {
	v, found := m[key]
	if !found {
		s.add("missing", "Field required", m, nil, key)
		return nil
	}
	return s.list(v, 1<<20, key)
}

func (s *bodyIssues) index(v any, key string, i ...any) int {
	switch x := v.(type) {
	case bool:
		if x {
			return 1
		}
		return 0
	case float64:
		if x != float64(int(x)) {
			s.add("int_from_float", "Input should be a valid integer, got a number with a fractional part", x, nil, append([]any{key}, i...)...)
		}
		return int(x)
	case string:
		n, bad := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{x} }}, key)
		if bad != nil {
			s.add(bad[0].Type, bad[0].Msg, x, nil, append([]any{key}, i...)...)
		}
		return n
	default:
		s.add("int_type", "Input should be a valid integer", v, nil, append([]any{key}, i...)...)
		return 0
	}
}

func description(m map[string]any, k string) string {
	if v, ok := m[k].(string); ok {
		return v
	}
	return ""
}

func (ch *Changes) parallel(m map[string]any, issues *bodyIssues) {
	key := "events_idx"
	if ch.Complete {
		key = "items_idx"
	}
	for i, x := range issues.array(m, key) {
		ch.Indices = append(ch.Indices, issues.index(x, key, i))
	}
	for i, x := range issues.array(m, "values") {
		ch.Values = append(ch.Values, issues.boolean(x, "values", i))
	}
	if len(*issues) == 0 && len(ch.Indices) != len(ch.Values) {
		issues.add("value_error", "Value error, "+key+" and values must have the same length", m, map[string]any{"error": map[string]any{}})
	}
}
