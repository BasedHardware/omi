package rules

import (
	"bytes"
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
)

// Violation is one reason a request body was refused: where, and the validation type the
// Python contract reports for it. The message text is not part of the contract.
type Violation struct {
	Loc  []string
	Type string
}

// Violation types this unit can report.
const (
	TypeMissing       = "missing"
	TypeJSONInvalid   = "json_invalid"
	TypeObject        = "model_attributes_type"
	TypeString        = "string_type"
	TypeTooShort      = "string_too_short"
	TypeTooLong       = "string_too_long"
	TypePattern       = "string_pattern_mismatch"
	TypeEnum          = "enum"
	TypeBool          = "bool_parsing"
	TypeInt           = "int_parsing"
	TypeFloat         = "float_parsing"
	TypeDatetime      = "datetime_from_date_parsing"
	TypeTimezoneAware = "timezone_aware"
	TypeList          = "list_type"
	TypeTooFew        = "too_short"
	TypeTooMany       = "too_long"
	TypeMin           = "greater_than_equal"
	TypeMax           = "less_than_equal"
	TypeValue         = "value_error"
)

// body reads the fields of one JSON object and collects violations.
type body struct {
	raw  map[string]any
	loc  []string
	errs []Violation
}

// decodeObject parses a JSON object, keeping numbers exact.
func decodeObject(data []byte, loc ...string) (*body, []Violation) {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil || decoder.More() {
		return nil, []Violation{{Loc: loc, Type: TypeJSONInvalid}}
	}
	raw, ok := value.(map[string]any)
	if !ok {
		return nil, []Violation{{Loc: loc, Type: TypeObject}}
	}
	return &body{raw: raw, loc: loc}, nil
}

func (b *body) fail(name, kind string) {
	b.errs = append(b.errs, Violation{Loc: append(slices.Clone(b.loc), name), Type: kind})
}

func (b *body) has(name string) bool { _, present := b.raw[name]; return present }

// null reports whether the field is absent or null.
func (b *body) null(name string) bool { return b.raw[name] == nil }

// text reads a string with length bounds in characters; max 0 means unbounded.
func (b *body) text(name string, minLen, maxLen int) string {
	s, ok := b.raw[name].(string)
	if !ok {
		b.fail(name, TypeString)
		return ""
	}
	switch n := len([]rune(s)); {
	case n < minLen:
		b.fail(name, TypeTooShort)
	case maxLen > 0 && n > maxLen:
		b.fail(name, TypeTooLong)
	}
	return s
}

func (b *body) optionalText(name string, minLen, maxLen int) *string {
	if b.null(name) {
		return nil
	}
	s := b.text(name, minLen, maxLen)
	return &s
}

func (b *body) optionalID(name string) *string {
	if b.null(name) {
		return nil
	}
	s, ok := b.raw[name].(string)
	switch {
	case !ok:
		b.fail(name, TypeString)
	case s == "":
		b.fail(name, TypeTooShort)
	case len(s) > 128:
		b.fail(name, TypeTooLong)
	case !StableID(s):
		b.fail(name, TypePattern)
	}
	return &s
}

func (b *body) enum(name string, allowed ...string) string {
	s, ok := b.raw[name].(string)
	if !ok || !slices.Contains(allowed, s) {
		b.fail(name, TypeEnum)
	}
	return s
}

func (b *body) optionalEnum(name string, allowed ...string) *string {
	if b.null(name) {
		return nil
	}
	s := b.enum(name, allowed...)
	return &s
}

// flag reads a boolean the lenient way the Python contract does: true and false, the
// numbers 0 and 1, and the usual spelled-out forms.
func (b *body) flag(name string) bool {
	switch v := b.raw[name].(type) {
	case bool:
		return v
	case json.Number:
		if v.String() == "0" || v.String() == "1" {
			return v.String() == "1"
		}
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "yes", "y", "on":
			return true
		case "0", "false", "f", "no", "n", "off":
			return false
		}
	}
	b.fail(name, TypeBool)
	return false
}

func (b *body) optionalFlag(name string) *bool {
	if b.null(name) {
		return nil
	}
	v := b.flag(name)
	return &v
}

func (b *body) integer(name string, minValue, maxValue int64) int64 {
	n, ok := wholeNumber(b.raw[name])
	switch {
	case !ok:
		b.fail(name, TypeInt)
	case n < minValue:
		b.fail(name, TypeMin)
	case n > maxValue:
		b.fail(name, TypeMax)
	}
	return n
}

func wholeNumber(v any) (int64, bool) {
	var text string
	switch x := v.(type) {
	case json.Number:
		text = x.String()
	case string:
		text = strings.TrimSpace(x)
	default:
		return 0, false
	}
	if n, err := strconv.ParseInt(text, 10, 64); err == nil {
		return n, true
	}
	f, err := strconv.ParseFloat(text, 64)
	if err != nil || f != math.Trunc(f) || math.Abs(f) > 1<<53 {
		return 0, false
	}
	return int64(f), true
}

func (b *body) optionalInteger(name string, minValue, maxValue int64) *int64 {
	if b.null(name) {
		return nil
	}
	n := b.integer(name, minValue, maxValue)
	return &n
}

func (b *body) optionalUnit(name string) *float64 {
	if b.null(name) {
		return nil
	}
	var text string
	switch x := b.raw[name].(type) {
	case json.Number:
		text = x.String()
	case string:
		text = strings.TrimSpace(x)
	}
	f, err := strconv.ParseFloat(text, 64)
	switch {
	case text == "" || err != nil || math.IsNaN(f):
		b.fail(name, TypeFloat)
	case f < 0:
		b.fail(name, TypeMin)
	case f > 1:
		b.fail(name, TypeMax)
	}
	return &f
}

// optionalAware reads an instant that must carry an offset.
func (b *body) optionalAware(name string) *time.Time {
	if b.null(name) {
		return nil
	}
	s, ok := b.raw[name].(string)
	if !ok {
		b.fail(name, TypeDatetime)
		return nil
	}
	if t, aware := ParseAwareInstant(s); aware {
		return &t
	}
	if _, naive := ParseInstant(s); naive {
		b.fail(name, TypeTimezoneAware)
		return nil
	}
	b.fail(name, TypeDatetime)
	return nil
}

func (b *body) optionalDue(name string) *Due {
	if b.null(name) {
		return nil
	}
	raw, ok := b.raw[name].(map[string]any)
	if !ok {
		b.fail(name, TypeObject)
		return nil
	}
	due, err := ParseDue(plain(raw))
	if err != nil {
		b.fail(name, TypeValue)
		return nil
	}
	return &due
}

func (b *body) evidence(name string) ([]Evidence, bool) {
	if !b.has(name) {
		return nil, false
	}
	rows, ok := b.raw[name].([]any)
	if !ok {
		b.fail(name, TypeList)
		return nil, true
	}
	out := make([]Evidence, 0, len(rows))
	for _, row := range rows {
		raw, isObject := row.(map[string]any)
		if !isObject {
			b.fail(name, TypeObject)
			continue
		}
		ref, err := ParseEvidence(plain(raw))
		if err != nil {
			b.fail(name, TypeValue)
			continue
		}
		out = append(out, ref)
	}
	return out, true
}

// plain converts decoded JSON numbers into the int64 and float64 the stored-value rules use.
func plain(raw map[string]any) map[string]any {
	out := make(map[string]any, len(raw))
	for name, value := range raw {
		out[name] = plainValue(value)
	}
	return out
}

func plainValue(v any) any {
	switch x := v.(type) {
	case json.Number:
		if n, err := x.Int64(); err == nil {
			return n
		}
		if f, err := x.Float64(); err == nil {
			return f
		}
		return x.String()
	case map[string]any:
		return plain(x)
	case []any:
		out := make([]any, 0, len(x))
		for _, item := range x {
			out = append(out, plainValue(item))
		}
		return out
	default:
		return v
	}
}

func statuses() []string {
	return []string{StatusActive, StatusCompleted, StatusCancelled, StatusSuperseded}
}

// reconcileDue applies the due-precision contract shared by create and update: a due value
// that is not an instant cannot carry due_at, an instant due must agree with due_at, and an
// instant due supplies due_at. It reports false when the two disagree.
func reconcileDue(due *Due, dueAt *time.Time) (*time.Time, bool) {
	if due == nil {
		return dueAt, true
	}
	if due.Kind != "instant" {
		return dueAt, dueAt == nil
	}
	if dueAt != nil && !dueAt.Equal(*due.Instant) {
		return dueAt, false
	}
	return due.Instant, true
}
