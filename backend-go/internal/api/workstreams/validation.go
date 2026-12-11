package workstreams

import (
	"bytes"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type bodyDecoder struct {
	payload map[string]any
	issues  []apix.Issue
}

func (d *bodyDecoder) add(field, kind, message string) {
	d.issues = append(d.issues, apix.Issue{Type: kind, Loc: []any{"body", field}, Msg: message, Input: d.payload[field]})
}

func (d *bodyDecoder) text(field string, minimum, maximum int, required bool) *string {
	raw, exists := d.payload[field]
	if !exists && required {
		d.add(field, "missing", "Field required")
		return nil
	}
	if raw == nil && !required {
		return nil
	}
	value, ok := raw.(string)
	switch {
	case !ok:
		d.add(field, "string_type", "Input should be a valid string")
	case utf8.RuneCountInString(value) < minimum:
		d.add(field, "string_too_short", "String is too short")
	case utf8.RuneCountInString(value) > maximum:
		d.add(field, "string_too_long", "String is too long")
	default:
		return &value
	}
	return nil
}

func invalidValue(kind, source, field string, input any) apix.Issue {
	return apix.Issue{Type: kind, Loc: []any{source, field}, Msg: "Invalid " + field, Input: input}
}

func validationError(kind, source, field string, input any) *apix.Error {
	return apix.Invalid(invalidValue(kind, source, field, input))
}

func queryInteger(name, raw string, minimum, maximum int64) (int64, *apix.Issue) {
	n, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64)
	switch {
	case err != nil:
		issue := invalidValue("int_parsing", "query", name, raw)
		return 0, &issue
	case n < minimum:
		issue := invalidValue("greater_than_equal", "query", name, raw)
		return 0, &issue
	case n > maximum:
		issue := invalidValue("less_than_equal", "query", name, raw)
		return 0, &issue
	default:
		return n, nil
	}
}

// requestBody keeps the decoded object so one request can report validation
// issues in field order, including unknown fields after declared fields.
func requestBody(body []byte) (*bodyDecoder, *apix.Error) {
	if len(body) == 0 || bytes.Equal(bytes.TrimSpace(body), []byte("null")) {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var input any
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	if err := decoder.Decode(&input); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return nil, apix.BadJSON(max(0, syntax.Offset-1))
		}
		return nil, apix.BadJSON(int64(len(body)))
	}
	if !json.Valid(body) {
		return nil, apix.BadJSON(decoder.InputOffset())
	}
	payload, ok := input.(map[string]any)
	if !ok {
		return nil, apix.Invalid(apix.Issue{
			Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid object", Input: input,
		})
	}
	return &bodyDecoder{payload: payload}, nil
}

func (d *bodyDecoder) enum(name string, choices []string, fallback string) string {
	raw, exists := d.payload[name]
	if !exists {
		if fallback == "" {
			d.add(name, "missing", "Field required")
		}
		return fallback
	}
	value, ok := raw.(string)
	if !ok || !slices.Contains(choices, value) {
		d.add(name, "enum", "Input should be one of the permitted values")
	}
	return value
}

func (d *bodyDecoder) integer(name string, minimum int64) int64 {
	raw, found := d.payload[name]
	if !found {
		d.add(name, "missing", "Field required")
		return 0
	}
	n, err := strconv.ParseInt(strings.TrimSpace(pythonString(raw)), 10, 64)
	if err != nil {
		d.add(name, "int_parsing", "Input should be a valid integer")
	} else if n < minimum {
		d.add(name, "greater_than_equal", "Input is below the minimum")
	}
	return n
}

func (d *bodyDecoder) extras(names ...string) {
	var unknown []string
	for key := range d.payload {
		if !slices.Contains(names, key) {
			unknown = append(unknown, key)
		}
	}
	slices.Sort(unknown)
	for _, key := range unknown {
		d.add(key, "extra_forbidden", "Extra inputs are not permitted")
	}
}

func (d *bodyDecoder) finish() *apix.Error {
	if len(d.issues) > 0 {
		return apix.Invalid(d.issues...)
	}
	return nil
}

func (d *bodyDecoder) requiredText(name string, minimum, maximum int) string {
	if text := d.text(name, minimum, maximum, true); text != nil {
		return *text
	}
	return ""
}

func (d *bodyDecoder) optionalID(name string) *string {
	id := d.text(name, 0, 128, false)
	if id != nil && !stableID(*id) {
		d.add(name, "string_pattern_mismatch", "Input must be a stable ID")
	}
	return id
}

func bodyList[T any](d *bodyDecoder, name string, maximum int) []T {
	out := []T{}
	raw, present := d.payload[name]
	if !present {
		return out
	}
	rows, ok := raw.([]any)
	if !ok {
		d.add(name, "list_type", "Input should be a valid list")
		return out
	}
	if len(rows) > maximum {
		d.add(name, "too_long", "List is too long")
		return out
	}
	for n, row := range rows {
		data, err := json.Marshal(row)
		if err == nil && row != nil {
			var decoded T
			decoder := json.NewDecoder(bytes.NewReader(data))
			decoder.DisallowUnknownFields()
			if err = decoder.Decode(&decoded); err == nil {
				out = append(out, decoded)
				continue
			}
		}
		d.issues = append(d.issues, apix.Issue{
			Type: "value_error", Loc: []any{"body", name, n}, Msg: "Invalid list entry", Input: row,
		})
	}
	return out
}

func (d *bodyDecoder) evidence() []EvidenceRef {
	const name = "evidence_refs"
	before := len(d.issues)
	refs := bodyList[EvidenceRef](d, name, 50)
	if len(d.issues) != before {
		return refs
	}
	for n, ref := range refs {
		if !ref.valid() {
			d.issues = append(d.issues, apix.Issue{
				Type: "value_error", Loc: []any{"body", name, n}, Msg: "Invalid evidence reference", Input: ref,
			})
		}
	}
	return refs
}
