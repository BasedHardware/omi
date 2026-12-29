package rules

import (
	"bytes"
	"encoding/json"
	"strconv"
	"unicode/utf8"
)

// Violation is one reason a request is refused with 422: where the bad value is and the
// Python validator's error type. The message text is not part of the contract.
type Violation struct {
	Loc  []any
	Type string
}

// The validator error types this unit emits.
const (
	TypeMissing       = "missing"
	TypeJSONInvalid   = "json_invalid"
	TypeNotObject     = "model_attributes_type"
	TypeString        = "string_type"
	TypeStringShort   = "string_too_short"
	TypeStringLong    = "string_too_long"
	TypeInt           = "int_type"
	TypeIntParsing    = "int_parsing"
	TypeIntFromFloat  = "int_from_float"
	TypeBoolParsing   = "bool_parsing"
	TypeList          = "list_type"
	TypeTooShort      = "too_short"
	TypeTooLong       = "too_long"
	TypeValue         = "value_error"
	TypeGreaterEqual  = "greater_than_equal"
	TypeLessEqual     = "less_than_equal"
	maxReorderFolders = 100
)

// body is a decoded JSON object and the violations found while reading it.
type body struct {
	fields     map[string]json.RawMessage
	violations []Violation
}

func parseBody(raw []byte) body {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || string(trimmed) == "null" {
		return body{violations: []Violation{{Loc: []any{"body"}, Type: TypeMissing}}}
	}
	if !json.Valid(trimmed) {
		return body{violations: []Violation{{Loc: []any{"body"}, Type: TypeJSONInvalid}}}
	}
	var fields map[string]json.RawMessage
	if trimmed[0] != '{' || json.Unmarshal(trimmed, &fields) != nil {
		return body{violations: []Violation{{Loc: []any{"body"}, Type: TypeNotObject}}}
	}
	return body{fields: fields}
}

func (b *body) refuse(field, kind string) {
	b.violations = append(b.violations, Violation{Loc: []any{"body", field}, Type: kind})
}

func isNull(raw json.RawMessage) bool { return raw == nil || string(raw) == "null" }

// text reads an optional string field with length bounds in characters.
func (b *body) text(field string, low, high int) *string {
	raw := b.fields[field]
	if isNull(raw) {
		return nil
	}
	var value string
	if raw[0] != '"' || json.Unmarshal(raw, &value) != nil {
		b.refuse(field, TypeString)
		return nil
	}
	switch n := utf8.RuneCountInString(value); {
	case n < low:
		b.refuse(field, TypeStringShort)
		return nil
	case high > 0 && n > high:
		b.refuse(field, TypeStringLong)
		return nil
	}
	return &value
}

// integer reads an optional integer field with the Python model's lax coercion.
func (b *body) integer(field string) *int64 {
	raw := b.fields[field]
	if isNull(raw) {
		return nil
	}
	var value any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if decoder.Decode(&value) != nil {
		b.refuse(field, TypeInt)
		return nil
	}
	switch typed := value.(type) {
	case json.Number:
		if whole, err := strconv.ParseInt(typed.String(), 10, 64); err == nil {
			return &whole
		}
		float, err := typed.Float64()
		if whole, ok := LaxInt(float); err == nil && ok {
			return &whole
		}
		b.refuse(field, TypeIntFromFloat)
	case string:
		if whole, ok := LaxInt(typed); ok {
			return &whole
		}
		b.refuse(field, TypeIntParsing)
	case bool:
		whole, _ := LaxInt(typed)
		return &whole
	default:
		b.refuse(field, TypeInt)
	}
	return nil
}

// ids reads a required list of strings.
func (b *body) ids(field string) []string {
	raw, present := b.fields[field]
	if !present {
		b.refuse(field, TypeMissing)
		return nil
	}
	var items []json.RawMessage
	if isNull(raw) || raw[0] != '[' || json.Unmarshal(raw, &items) != nil {
		b.refuse(field, TypeList)
		return nil
	}
	ids := make([]string, 0, len(items))
	for i, item := range items {
		var id string
		if len(item) == 0 || item[0] != '"' || json.Unmarshal(item, &id) != nil {
			b.violations = append(b.violations, Violation{Loc: []any{"body", field, i}, Type: TypeString})
			continue
		}
		ids = append(ids, id)
	}
	return ids
}

// DecodeCreate validates a create request: a name of 1 to 100 characters, an optional
// description of at most 500, optional colour and icon strings.
func DecodeCreate(raw []byte) (Draft, []Violation) {
	b := parseBody(raw)
	if b.violations != nil {
		return Draft{}, b.violations
	}
	if _, present := b.fields["name"]; !present {
		b.refuse("name", TypeMissing)
	} else if isNull(b.fields["name"]) {
		b.refuse("name", TypeString)
	}
	var draft Draft
	if name := b.text("name", 1, maxName); name != nil {
		draft.Name = *name
	}
	draft.Description = b.text("description", 0, maxDescription)
	draft.Color = b.text("color", 0, 0)
	draft.Icon = b.text("icon", 0, 0)
	return draft, b.violations
}

// DecodeUpdate validates an update request. Every field is optional; a null name, colour,
// icon or order is the same as leaving it out, and a null description clears it.
func DecodeUpdate(raw []byte) (Patch, []Violation) {
	b := parseBody(raw)
	if b.violations != nil {
		return Patch{}, b.violations
	}
	_, described := b.fields["description"]
	patch := Patch{Name: b.text("name", 1, maxName), Description: b.text("description", 0, maxDescription),
		DescriptionSent: described, Color: b.text("color", 0, 0), Icon: b.text("icon", 0, 0),
		Order: b.integer("order")}
	return patch, b.violations
}

// DecodeMove validates a single move request and returns the target folder id. Nil (absent
// or null) and "" both mean "no folder"; they are kept apart because each is stored as sent.
func DecodeMove(raw []byte) (*string, []Violation) {
	b := parseBody(raw)
	if b.violations != nil {
		return nil, b.violations
	}
	return b.text("folder_id", 0, 0), b.violations
}

// TargetID is the folder a move names, or "" when it names none.
func TargetID(target *string) string {
	if target == nil {
		return ""
	}
	return *target
}

// DecodeBulkMove validates a bulk move request: a list of conversation ids, at most
// MaxBulkMove of them.
func DecodeBulkMove(raw []byte) ([]string, []Violation) {
	b := parseBody(raw)
	if b.violations != nil {
		return nil, b.violations
	}
	ids := b.ids("conversation_ids")
	if b.violations == nil && len(ids) > MaxBulkMove {
		b.refuse("conversation_ids", TypeTooLong)
	}
	return ids, b.violations
}

// DecodeReorder validates a reorder request: 1 to 100 folder ids with no id twice.
func DecodeReorder(raw []byte) ([]string, []Violation) {
	b := parseBody(raw)
	if b.violations != nil {
		return nil, b.violations
	}
	ids := b.ids("folder_ids")
	if b.violations != nil {
		return nil, b.violations
	}
	seen := make(map[string]struct{}, len(ids))
	for _, id := range ids {
		seen[id] = struct{}{}
	}
	switch {
	case len(ids) < 1:
		b.refuse("folder_ids", TypeTooShort)
	case len(ids) > maxReorderFolders:
		b.refuse("folder_ids", TypeTooLong)
	case len(seen) != len(ids):
		b.refuse("folder_ids", TypeValue)
	}
	return ids, b.violations
}

// Page is the paging of a folder's conversations.
type Page struct {
	Platform, AppVersion string
	Limit, Offset        int
	IncludeDiscarded     bool
}

// DecodePage validates the paging query of a folder's conversations: limit 1 to 1000
// (default 100), offset at least 0 (default 0), include_discarded a boolean (default
// false). Each argument is the query values of one parameter; the last value is used.
func DecodePage(limit, offset, includeDiscarded []string) (Page, []Violation) {
	page := Page{Limit: 100}
	var violations []Violation
	bounded := func(name string, values []string, low, high int, into *int) {
		if len(values) == 0 {
			return
		}
		parsed, ok := LaxInt(values[len(values)-1])
		kind := ""
		switch {
		case !ok:
			kind = TypeIntParsing
		case parsed < int64(low):
			kind = TypeGreaterEqual
		case high > 0 && parsed > int64(high):
			kind = TypeLessEqual
		}
		if kind != "" {
			violations = append(violations, Violation{Loc: []any{"query", name}, Type: kind})
			return
		}
		*into = int(parsed)
	}
	bounded("limit", limit, 1, 1000, &page.Limit)
	bounded("offset", offset, 0, 0, &page.Offset)
	if len(includeDiscarded) != 0 {
		flag, ok := LaxBool(includeDiscarded[len(includeDiscarded)-1])
		if !ok {
			violations = append(violations, Violation{Loc: []any{"query", "include_discarded"}, Type: TypeBoolParsing})
		}
		page.IncludeDiscarded = flag
	}
	return page, violations
}
