package conversationwrites

import (
	"encoding/json"
	"errors"
	"math"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Keep FastAPI's ctx for constraints and model validators, which apix.Issue omits.
type issue struct {
	Type    string         `json:"type"`
	Loc     []any          `json:"loc"`
	Msg     string         `json:"msg"`
	Input   any            `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}

func invalid(issues ...issue) *apix.Error {
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: issues}
}

func decode(in apix.Input, kind Kind) (Edit, *apix.Error) {
	edit := Edit{ID: in.Path("conversation_id"), Kind: kind}
	if kind == Events || kind == Summary {
		body, err := parseBody(in.Body)
		if err != nil {
			return edit, err
		}
		if kind == Events {
			return decodeEvents(body, edit)
		}
		return decodeSummary(body, edit)
	}
	key := string(kind)
	if kind == Visibility {
		key = "value"
	}
	loc := []any{"query", key}
	values := in.Query(key)
	if len(values) == 0 {
		return edit, invalid(issue{Type: "missing", Loc: loc, Msg: "Field required"})
	}
	value := values[len(values)-1]
	if kind == Starred {
		flag, ok := boolean(value)
		if !ok {
			return edit, invalid(boolError(loc, value))
		}
		edit.Starred = flag
	} else {
		if kind == Visibility && !rules.Visibility(value) {
			const expected = "'private', 'shared' or 'public'"
			return edit, invalid(issue{Type: "enum", Loc: loc, Msg: "Input should be " + expected, Input: value, Context: map[string]any{"expected": expected}})
		}
		edit.Text = value
	}
	return edit, nil
}

func parseBody(raw []byte) (map[string]any, *apix.Error) {
	var input any
	if len(raw) > 0 {
		if err := json.Unmarshal(raw, &input); err != nil {
			if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
				offset := syntax.Offset
				if syntax.Error() != "unexpected end of JSON input" {
					offset--
				}
				return nil, apix.BadJSON(int64(utf8.RuneCount(raw[:offset])))
			}
			return nil, apix.BadJSON(0)
		}
	}
	if input == nil {
		return nil, invalid(issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	body, ok := input.(map[string]any)
	if !ok {
		return nil, invalid(issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: input})
	}
	return body, nil
}

func missing(body map[string]any, key string) issue {
	return issue{Type: "missing", Loc: []any{"body", key}, Msg: "Field required", Input: body}
}

func decodeSummary(body map[string]any, edit Edit) (Edit, *apix.Error) {
	var issues []issue
	if app := body["app_id"]; app != nil {
		if id, ok := app.(string); ok {
			edit.AppID = &id
		} else {
			issues = append(issues, issue{Type: "string_type", Loc: []any{"body", "app_id"}, Msg: "Input should be a valid string", Input: app})
		}
	}
	raw, exists := body["content"]
	content, ok := raw.(string)
	loc := []any{"body", "content"}
	switch {
	case !exists:
		issues = append(issues, missing(body, "content"))
	case !ok:
		issues = append(issues, issue{Type: "string_type", Loc: loc, Msg: "Input should be a valid string", Input: raw})
	case content == "":
		issues = append(issues, issue{Type: "string_too_short", Loc: loc, Msg: "String should have at least 1 character", Input: content, Context: map[string]any{"min_length": 1}})
	case utf8.RuneCountInString(content) > 10000:
		issues = append(issues, issue{Type: "string_too_long", Loc: loc, Msg: "String should have at most 10000 characters", Input: content, Context: map[string]any{"max_length": 10000}})
	}
	if len(issues) > 0 {
		return edit, invalid(issues...)
	}
	edit.Text = content
	return edit, nil
}

func eventList(body map[string]any, key string, issues *[]issue) []any {
	raw, exists := body[key]
	if !exists {
		*issues = append(*issues, missing(body, key))
		return nil
	}
	list, ok := raw.([]any)
	if !ok {
		*issues = append(*issues, issue{Type: "list_type", Loc: []any{"body", key}, Msg: "Input should be a valid list", Input: raw})
	}
	return list
}

func decodeEvents(body map[string]any, edit Edit) (Edit, *apix.Error) {
	var issues []issue
	for i, item := range eventList(body, "events_idx", &issues) {
		index, problem := eventIndex(item)
		if problem.Type != "" {
			problem.Loc = []any{"body", "events_idx", i}
			issues = append(issues, problem)
		}
		edit.Indices = append(edit.Indices, index)
	}
	for i, item := range eventList(body, "values", &issues) {
		flag, valid := boolean(item)
		if !valid {
			issues = append(issues, boolError([]any{"body", "values", i}, item))
		}
		edit.Values = append(edit.Values, flag)
	}
	if len(issues) > 0 {
		return edit, invalid(issues...)
	}
	if len(edit.Indices) != len(edit.Values) {
		return edit, invalid(issue{Type: "value_error", Loc: []any{"body"}, Msg: "Value error, events_idx and values must have the same length", Input: body, Context: map[string]any{"error": struct{}{}}})
	}
	return edit, nil
}

// Pydantic permits whitespace, digit separators and a zero fractional part.
func integerText(v string) string {
	s := strings.TrimSpace(v)
	if head, tail, found := strings.Cut(s, "."); found && tail != "" && strings.Trim(tail, "0") == "" {
		s = head
	}
	if strings.Contains(s, "_") {
		for i, r := range s {
			if r == '_' && (i == 0 || i == len(s)-1 || s[i-1] < '0' || s[i-1] > '9' || s[i+1] < '0' || s[i+1] > '9') {
				s = ""
				break
			}
		}
		s = strings.ReplaceAll(s, "_", "")
	}
	return s
}

func eventIndex(item any) (int, issue) {
	switch v := item.(type) {
	case bool:
		if v {
			return 1, issue{}
		}
		return 0, issue{}
	case float64:
		if math.Trunc(v) == v {
			return int(v), issue{}
		}
		return 0, issue{Type: "int_from_float", Msg: "Input should be a valid integer, got a number with a fractional part", Input: item}
	case string:
		s := integerText(v)
		n, err := strconv.Atoi(s)
		if err == nil {
			return n, issue{}
		}
		// A valid index outside any Firestore array.
		if errors.Is(err, strconv.ErrRange) {
			return -1, issue{}
		}
		return 0, issue{Type: "int_parsing", Msg: "Input should be a valid integer, unable to parse string as an integer", Input: item}
	default:
		return 0, issue{Type: "int_type", Msg: "Input should be a valid integer", Input: item}
	}
}

func boolean(item any) (bool, bool) {
	switch v := item.(type) {
	case bool:
		return v, true
	case float64:
		return v == 1, v == 0 || v == 1
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "yes", "y", "on":
			return true, true
		case "0", "false", "f", "no", "n", "off":
			return false, true
		}
	}
	return false, false
}

func boolError(loc []any, item any) issue {
	_, text := item.(string)
	number, numeric := item.(float64)
	if text || (numeric && math.Trunc(number) == number) {
		return issue{Type: "bool_parsing", Loc: loc, Msg: "Input should be a valid boolean, unable to interpret input", Input: item}
	}
	return issue{Type: "bool_type", Loc: loc, Msg: "Input should be a valid boolean", Input: item}
}
