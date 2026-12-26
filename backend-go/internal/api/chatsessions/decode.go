package chatsessions

import (
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type validation struct{ issues []apix.Issue }

func (v *validation) issue(kind, source, field, message string, value any) {
	v.issues = append(v.issues, apix.Issue{Type: kind, Loc: []any{source, field}, Msg: message, Input: value})
}

func (v *validation) err() *apix.Error {
	if len(v.issues) == 0 {
		return nil
	}
	return apix.Invalid(v.issues...)
}

func bodyObject(in apix.Input) (map[string]json.RawMessage, *apix.Error) {
	if len(in.Body) == 0 {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(in.Body, &fields); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return nil, apix.BadJSON(max(0, syntax.Offset-1))
		}
		var input any
		if err := json.Unmarshal(in.Body, &input); err != nil {
			return nil, apix.BadJSON(0)
		}
		return nil, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"},
			Msg: "Input should be a valid dictionary or object to extract fields from", Input: input})
	}
	if fields == nil {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	return fields, nil
}

func (v *validation) optionalString(fields map[string]json.RawMessage, name string, maxLen int) *string {
	raw := fields[name]
	if raw == nil || string(raw) == "null" {
		return nil
	}
	var value string
	if err := json.Unmarshal(raw, &value); err != nil {
		v.issue("string_type", "body", name, "Input should be a valid string", raw)
		return nil
	}
	if utf8.RuneCountInString(value) > maxLen {
		v.issue("string_too_long", "body", name, "String should have at most "+strconv.Itoa(maxLen)+" characters", value)
		v.issues[len(v.issues)-1].Context = map[string]any{"max_length": maxLen}
	}
	return &value
}

func query(in apix.Input, name string) *string {
	values := in.Query(name)
	if len(values) == 0 {
		return nil
	}
	return &values[len(values)-1]
}

func (v *validation) queryInt(in apix.Input, name string, fallback, lower, upper int) int {
	raw := query(in, name)
	if raw == nil {
		return fallback
	}
	n, issues := apix.QueryInt(in, name)
	switch {
	case issues != nil:
		v.issues = append(v.issues, issues...)
	case n < lower:
		v.issues = append(v.issues, apix.Issue{Type: "greater_than_equal", Loc: []any{"query", name}, Msg: "Input should be greater than or equal to " + strconv.Itoa(lower), Input: *raw, Context: map[string]any{"ge": lower}})
	case upper > 0 && n > upper:
		v.issues = append(v.issues, apix.Issue{Type: "less_than_equal", Loc: []any{"query", name}, Msg: "Input should be less than or equal to " + strconv.Itoa(upper), Input: *raw, Context: map[string]any{"le": upper}})
	}
	return n
}

func (v *validation) bodyStarred(raw json.RawMessage) *bool {
	if raw == nil || string(raw) == "null" {
		return nil
	}
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		v.issue("bool_type", "body", "starred", "Input should be a valid boolean", nil)
		return nil
	}
	switch x := value.(type) {
	case string:
		b, issues := apix.QueryBool(apix.Input{Query: func(string) []string { return []string{x} }}, "starred")
		if issues != nil {
			v.issue("bool_parsing", "body", "starred", issues[0].Msg, x)
			return nil
		}
		return &b
	case bool:
		return &x
	case float64:
		if x == 0 || x == 1 {
			b := x == 1
			return &b
		}
		v.issue("bool_parsing", "body", "starred", "Input should be a valid boolean, unable to interpret input", value)
	default:
		v.issue("bool_type", "body", "starred", "Input should be a valid boolean", value)
	}
	return nil
}

func decodeCreate(in apix.Input) (CreateSession, *apix.Error) {
	fields, err := bodyObject(in)
	if err != nil {
		return CreateSession{}, err
	}
	var v validation
	req := CreateSession{Title: v.optionalString(fields, "title", 500), AppID: v.optionalString(fields, "app_id", 200)}
	return req, v.err()
}

func decodeSessionList(in apix.Input) (SessionList, *apix.Error) {
	var v validation
	req := SessionList{AppID: query(in, "app_id"), Limit: v.queryInt(in, "limit", 50, 1, 500),
		Offset: v.queryInt(in, "offset", 0, 0, 0)}
	if len(in.Query("starred")) > 0 {
		starred, issues := apix.QueryBool(in, "starred")
		v.issues = append(v.issues, issues...)
		req.Starred = &starred
	}
	return req, v.err()
}

func documentID(id string) bool {
	return id != "" && id != "." && id != ".." && len(id) <= 1500 && !strings.ContainsAny(id, "/\x00")
}

func decodeID(in apix.Input) (string, *apix.Error) {
	id := in.Path("session_id")
	if !documentID(id) {
		return "", &apix.Error{Status: 404, Reason: SessionMissing, Detail: "Chat session not found"}
	}
	return id, nil
}

func decodePatch(in apix.Input) (SessionPatch, *apix.Error) {
	id, idErr := decodeID(in)
	if idErr != nil {
		return SessionPatch{}, idErr
	}
	fields, err := bodyObject(in)
	if err != nil {
		return SessionPatch{}, err
	}
	var v validation
	req := SessionPatch{ID: id, Title: v.optionalString(fields, "title", 500), Starred: v.bodyStarred(fields["starred"])}
	return req, v.err()
}

func messageScope(in apix.Input) MessageScope {
	req := MessageScope{AppID: query(in, "app_id")}
	if sessionID := query(in, "session_id"); sessionID != nil {
		req.SessionID = *sessionID
	}
	return req
}

func decodeMessages(in apix.Input) (MessageQuery, *apix.Error) {
	var v validation
	req := MessageQuery{MessageScope: messageScope(in), Limit: v.queryInt(in, "limit", 100, 1, 1000),
		Offset: v.queryInt(in, "offset", 0, 0, 0)}
	return req, v.err()
}

func decodeReconcile(in apix.Input) (MessageQuery, *apix.Error) {
	var v validation
	req := MessageQuery{MessageScope: messageScope(in), Limit: v.queryInt(in, "limit", 100, 1, 100)}
	if cursor := query(in, "cursor"); cursor != nil {
		req.Cursor = *cursor
		switch {
		case req.Cursor == "":
			v.issue("string_too_short", "query", "cursor", "String should have at least 1 character", *cursor)
			v.issues[len(v.issues)-1].Context = map[string]any{"min_length": 1}
		case utf8.RuneCountInString(req.Cursor) > 200:
			v.issue("string_too_long", "query", "cursor", "String should have at most 200 characters", *cursor)
			v.issues[len(v.issues)-1].Context = map[string]any{"max_length": 200}
		case len(v.issues) == 0 && !documentID(req.Cursor):
			return MessageQuery{}, &apix.Error{Status: 400, Reason: InvalidCursor, Detail: "invalid message reconciliation cursor"}
		}
	}
	return req, v.err()
}
