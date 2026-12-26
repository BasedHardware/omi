package rules

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
)

// ValidateOutcome validates the body of POST /v1/proactivity/items/{item_id}/outcomes as
// FastAPI and pydantic validate ProactivityOutcomeRequest (models/proactivity.py:48-62):
// a JSON object with exactly event_id (a UUID), action, surface and channel. It returns
// nil for a valid body. The route records nothing, so no value is returned.
//
// contentType decides whether the body is read as JSON at all: FastAPI parses it when the
// header is absent or names application/json or application/*+json, and otherwise treats
// the bytes as a non-object.
func ValidateOutcome(contentType string, body []byte) []FieldError {
	if len(body) == 0 {
		return []FieldError{{Loc: []any{"body"}, Type: "missing", Msg: msgMissing}}
	}
	if !jsonContentType(contentType) {
		return []FieldError{notAnObject(string(body))}
	}
	keys, fields, failure := topLevelObject(body)
	if failure != nil {
		return []FieldError{*failure}
	}
	whole := json.RawMessage(body)
	errs := Collect(
		checkUUID(fields, "event_id", whole),
		checkLiteral(fields, "action", outcomeActions(), whole),
		checkLiteral(fields, "surface", []string{"ios", "android", "macos", "windows"}, whole),
		checkLiteral(fields, "channel", []string{"feed", "push"}, whole),
	)
	for _, key := range keys {
		switch key {
		case "event_id", "action", "surface", "channel":
		default:
			errs = append(errs, FieldError{
				Loc: []any{"body", key}, Type: "extra_forbidden", Msg: "Extra inputs are not permitted",
				Input: fields[key],
			})
		}
	}
	return errs
}

func outcomeActions() []string {
	return []string{
		"shown", "opened", "accepted", "thumbs_up", "replied", "thumbs_down",
		"producer_disabled", "dismissed", "timeout",
	}
}

func notAnObject(input any) FieldError {
	return FieldError{
		Loc: []any{"body"}, Type: "model_attributes_type", Input: input,
		Msg: "Input should be a valid dictionary or object to extract fields from",
	}
}

func jsonContentType(value string) bool {
	if value == "" {
		return true
	}
	media, _, _ := strings.Cut(value, ";")
	main, sub, found := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
	return found && main == "application" && (sub == "json" || strings.HasSuffix(sub, "+json"))
}

// topLevelObject reads a JSON object's keys in the order first sent and each key's last
// value. A syntax error, null and a non-object each have their own FastAPI error.
func topLevelObject(body []byte) ([]string, map[string]json.RawMessage, *FieldError) {
	if !json.Valid(body) {
		var probe any
		offset := int64(0)
		var syntax *json.SyntaxError
		if err := json.Unmarshal(body, &probe); errors.As(err, &syntax) {
			offset = syntax.Offset
		}
		// The offset is encoding/json's, not Python's (departure E8).
		return nil, nil, &FieldError{
			Loc: []any{"body", int(offset)}, Type: "json_invalid", Msg: "JSON decode error", Input: struct{}{},
		}
	}
	trimmed := bytes.TrimLeft(body, " \t\r\n")
	if bytes.HasPrefix(trimmed, []byte("null")) {
		return nil, nil, &FieldError{Loc: []any{"body"}, Type: "missing", Msg: msgMissing}
	}
	failure := notAnObject(json.RawMessage(body))
	if !bytes.HasPrefix(trimmed, []byte("{")) {
		return nil, nil, &failure
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	if _, err := dec.Token(); err != nil {
		return nil, nil, &failure
	}
	var keys []string
	fields := map[string]json.RawMessage{}
	for dec.More() {
		token, err := dec.Token()
		key, isKey := token.(string)
		var value json.RawMessage
		if err != nil || !isKey || dec.Decode(&value) != nil {
			return nil, nil, &failure
		}
		if _, seen := fields[key]; !seen {
			keys = append(keys, key)
		}
		fields[key] = value
	}
	return keys, fields, nil
}

func stringField(fields map[string]json.RawMessage, name string) (value string, present, isString bool) {
	raw, present := fields[name]
	if !present {
		return "", false, false
	}
	if err := json.Unmarshal(raw, &value); err != nil || !bytes.HasPrefix(bytes.TrimLeft(raw, " \t\r\n"), []byte(`"`)) {
		return "", true, false
	}
	return value, true, true
}

func checkLiteral(fields map[string]json.RawMessage, name string, allowed []string, whole json.RawMessage) *FieldError {
	value, present, isString := stringField(fields, name)
	switch {
	case !present:
		return &FieldError{Loc: []any{"body", name}, Type: "missing", Msg: msgMissing, Input: whole}
	case !isString || !slices.Contains(allowed, value):
		return literalError([]any{"body", name}, allowed, fields[name])
	}
	return nil
}

func checkUUID(fields map[string]json.RawMessage, name string, whole json.RawMessage) *FieldError {
	value, present, isString := stringField(fields, name)
	switch {
	case !present:
		return &FieldError{Loc: []any{"body", name}, Type: "missing", Msg: msgMissing, Input: whole}
	case !isString:
		return &FieldError{
			Loc: []any{"body", name}, Type: "uuid_type", Input: fields[name],
			Msg: "UUID input should be a string, bytes or UUID object",
		}
	case !IsUUID(value):
		reason := fmt.Sprintf("invalid length: expected length 32 for simple format, found %d", len(value))
		for i, c := range value {
			if !strings.ContainsRune("0123456789abcdefABCDEF-", c) {
				reason = fmt.Sprintf("invalid character: expected an optional prefix of `urn:uuid:` followed by [0-9a-fA-F-], found `%c` at %d", c, i+1)
				break
			}
		}
		return &FieldError{
			Loc: []any{"body", name}, Type: "uuid_parsing", Msg: "Input should be a valid UUID, " + reason, Input: fields[name], Context: map[string]any{"error": reason},
		}
	}
	return nil
}

// IsUUID accepts the four text forms pydantic accepts: 32 hex digits, the hyphenated
// 8-4-4-4-12 form, that form in braces, and that form after "urn:uuid:".
func IsUUID(s string) bool {
	if rest, ok := strings.CutPrefix(s, "urn:uuid:"); ok {
		return hyphenatedUUID(rest)
	}
	if len(s) == 38 && s[0] == '{' && s[37] == '}' {
		return hyphenatedUUID(s[1:37])
	}
	if len(s) == 32 {
		return allHex(s)
	}
	return hyphenatedUUID(s)
}

func hyphenatedUUID(s string) bool {
	if len(s) != 36 || s[8] != '-' || s[13] != '-' || s[18] != '-' || s[23] != '-' {
		return false
	}
	return allHex(s[:8] + s[9:13] + s[14:18] + s[19:23] + s[24:])
}

func allHex(s string) bool {
	for i := range len(s) {
		c := s[i]
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') && (c < 'A' || c > 'F') {
			return false
		}
	}
	return true
}
