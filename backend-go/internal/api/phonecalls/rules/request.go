package rules

import (
	"bytes"
	"encoding/json"
)

// Violation is one reason a request body is refused with 422: where the bad value is and
// the Python validator's error type and the value that failed.
type Violation struct {
	Loc   []any
	Type  string
	Input json.RawMessage
}

// The validator error types this unit emits.
const (
	TypeMissing     = "missing"
	TypeJSONInvalid = "json_invalid"
	TypeNotObject   = "model_attributes_type"
	TypeString      = "string_type"
)

// NumberRequest reads the body both verification routes take: an object with a string
// phone_number. It returns the number as sent, or why the body is refused.
func NumberRequest(raw []byte) (string, []Violation) {
	trimmed := bytes.Trim(raw, " \t\r\n")
	if len(raw) == 0 || string(trimmed) == "null" {
		return "", []Violation{{Loc: []any{"body"}, Type: TypeMissing}}
	}
	if !json.Valid(trimmed) {
		return "", []Violation{{Loc: []any{"body"}, Type: TypeJSONInvalid}}
	}
	var fields map[string]json.RawMessage
	if trimmed[0] != '{' || json.Unmarshal(trimmed, &fields) != nil {
		return "", []Violation{{Loc: []any{"body"}, Type: TypeNotObject, Input: trimmed}}
	}
	field, present := fields["phone_number"]
	if !present {
		return "", []Violation{{Loc: []any{"body", "phone_number"}, Type: TypeMissing, Input: trimmed}}
	}
	var number string
	if len(field) == 0 || field[0] != '"' || json.Unmarshal(field, &number) != nil {
		return "", []Violation{{Loc: []any{"body", "phone_number"}, Type: TypeString, Input: field}}
	}
	return number, nil
}
