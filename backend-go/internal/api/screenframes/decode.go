package screenframes

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func issue(where, field, kind, message string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: kind, Loc: []any{where, field}, Msg: message})
}

func decodeJSON[T any](in apix.Input, strict bool) (T, *apix.Error) {
	var result *T
	d := json.NewDecoder(bytes.NewReader(in.Body))
	if strict {
		d.DisallowUnknownFields()
	}
	err := d.Decode(&result)
	var syntax *json.SyntaxError
	switch {
	case errors.As(err, &syntax):
		return *new(T), apix.BadJSON(syntax.Offset - 1)
	case errors.Is(err, io.ErrUnexpectedEOF):
		return *new(T), apix.BadJSON(int64(len(in.Body)))
	case err != nil && json.Valid(in.Body) && bytes.TrimSpace(in.Body)[0] != '{':
		return *new(T), apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: json.RawMessage(in.Body)})
	case err != nil || result == nil:
		return *new(T), issue("body", "", "value_error", "Invalid request body")
	}
	if err := d.Decode(new(any)); !errors.Is(err, io.EOF) {
		return *new(T), apix.BadJSON(d.InputOffset())
	}
	return *result, nil
}

func query(in apix.Input, name string) string {
	values := in.Query(name)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

func queryInt(in apix.Input, name string, fallback, lower, upper int64) (int64, *apix.Error) {
	if len(in.Query(name)) == 0 {
		return fallback, nil
	}
	value, issues := apix.QueryInt(in, name)
	if issues != nil {
		return 0, apix.Invalid(issues...)
	}
	n := int64(value)
	if n >= lower && n <= upper {
		return n, nil
	}
	raw, _ := apix.QueryString(in, name)
	i := apix.Issue{Loc: []any{"query", name}, Input: raw}
	if n < lower {
		i.Type = "greater_than_equal"
		i.Context = map[string]any{"ge": lower}
		i.Msg = "Input should be greater than or equal to " + strconv.FormatInt(lower, 10)
	} else {
		i.Type = "less_than_equal"
		i.Context = map[string]any{"le": upper}
		i.Msg = "Input should be less than or equal to " + strconv.FormatInt(upper, 10)
	}
	return 0, apix.Invalid(i)
}

func pathID(in apix.Input, key string) (string, *apix.Error) {
	v := in.Path(key)
	if !Opaque(v) || len(v) > 1500 {
		return "", issue("path", key, "value_error", "Invalid identifier")
	}
	return v, nil
}

func conversationID(in apix.Input) (string, *apix.Error) {
	return pathID(in, "conversation_id")
}

func requestID(in apix.Input) (string, *apix.Error) { return pathID(in, "request_id") }

func textLength(s string, minLen, maxLen int) bool {
	n := utf8.RuneCountInString(s)
	return minLen <= n && n <= maxLen
}

func validDevice(in apix.Input, d Device) *apix.Error {
	if !textLength(d.ID, 1, 256) {
		var fields map[string]json.RawMessage
		if err := json.Unmarshal(in.Body, &fields); err != nil {
			return apix.BadJSON(0)
		}
		v := apix.Issue{Loc: []any{"body", "device_id"}, Input: fields["device_id"]}
		switch {
		case fields["device_id"] == nil:
			v.Type, v.Msg, v.Input = "missing", "Field required", fields
		case string(fields["device_id"]) == "null":
			v.Type, v.Msg = "string_type", "Input should be a valid string"
		case d.ID == "":
			v.Type, v.Msg, v.Context = "string_too_short", "String should have at least 1 character", map[string]any{"min_length": 1}
		default:
			v.Type, v.Msg, v.Context = "string_too_long", "String should have at most 256 characters", map[string]any{"max_length": 256}
		}
		return apix.Invalid(v)
	}
	if d.Generation < 0 {
		return issue("body", "account_generation", "greater_than_equal", "Input is below minimum")
	}
	return nil
}

func decodeSwitch(in apix.Input, name string) (bool, *apix.Error) {
	fields, err := decodeJSON[map[string]any](in, true)
	if err != nil {
		return false, err
	}
	for key, value := range fields {
		if key != name {
			return false, apix.Invalid(apix.Issue{Type: "extra_forbidden", Loc: []any{"body", key}, Msg: "Extra inputs are not permitted", Input: value})
		}
	}
	raw, ok := fields[name]
	if !ok {
		return false, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", name}, Msg: "Field required", Input: fields})
	}
	v := apix.Issue{Type: "bool_type", Loc: []any{"body", name}, Msg: "Input should be a valid boolean", Input: raw}
	var text string
	switch value := raw.(type) {
	case bool:
		return value, nil
	case string:
		text = value
	case float64:
		if value != float64(int64(value)) {
			return false, apix.Invalid(v)
		}
		text = strconv.FormatFloat(value, 'f', -1, 64)
	default:
		return false, apix.Invalid(v)
	}
	parsed, issues := apix.QueryBool(apix.Input{Query: func(string) []string { return []string{text} }}, name)
	if len(issues) > 0 {
		v.Msg, v.Type = issues[0].Msg, issues[0].Type
		return false, apix.Invalid(v)
	}
	return parsed, nil
}

func optional(v *string, limit int) bool {
	return v == nil || textLength(*v, 0, limit)
}

func trim(v *string) *string {
	if v != nil {
		value := strings.TrimSpace(*v)
		if value != "" {
			return &value
		}
	}
	return nil
}
