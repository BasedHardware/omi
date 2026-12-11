// Package taskintegrations defines the shared Python/Go task receipt contracts.
package taskintegrations

import (
	"encoding/json"
	"errors"
	"math"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Document is a validated Firestore or JSON object. Timestamps are time.Time values.
type Document = map[string]any

// Issue identifies the field and kind of invalid input.
type Issue struct {
	Path          []any
	Type, Message string
	Input         any
}

type check func(any) (any, []Issue)

type field struct {
	name     string
	check    check
	optional bool
	fallback any
}

func required(name string, validate check) field {
	return field{name: name, check: validate}
}

func optional(name string, validate check) field {
	return defaulted(name, validate, nil)
}

func defaulted(name string, validate check, fallback any) field {
	return field{name: name, check: validate, optional: true, fallback: fallback}
}

func object(fields ...field) check {
	return func(input any) (any, []Issue) {
		raw, ok := input.(map[string]any)
		if !ok {
			return fail(input, "model_attributes_type", "Input should be a valid dictionary or object to extract fields from")
		}
		out := make(Document, len(fields))
		var issues []Issue
		for _, f := range fields {
			value, exists := raw[f.name]
			switch {
			case !exists && !f.optional:
				issues = append(issues, Issue{[]any{f.name}, "missing", "Field required", nil})
			case !exists || (value == nil && f.optional && f.fallback == nil):
				out[f.name] = f.fallback
			default:
				normalized, invalid := f.check(value)
				out[f.name] = normalized
				issues = appendAt(issues, f.name, invalid)
			}
		}
		names := make([]string, 0, len(raw))
		for name := range raw {
			names = append(names, name)
		}
		sort.Strings(names)
		for _, name := range names {
			value := raw[name]
			if !slices.ContainsFunc(fields, func(f field) bool { return f.name == name }) {
				issues = append(issues, Issue{[]any{name}, "extra_forbidden", "Extra inputs are not permitted", value})
			}
		}
		return out, issues
	}
}

func appendAt(issues []Issue, part any, nested []Issue) []Issue {
	for _, issue := range nested {
		issue.Path = append([]any{part}, issue.Path...)
		issues = append(issues, issue)
	}
	return issues
}

func array(validate check, minItems, maxItems int) check {
	return func(input any) (any, []Issue) {
		raw, ok := input.([]any)
		switch {
		case !ok:
			return fail(input, "list_type", "Input should be a valid list")
		case len(raw) < minItems:
			return fail(input, "too_short", "List is too short")
		case maxItems >= 0 && len(raw) > maxItems:
			return fail(input, "too_long", "List is too long")
		}
		out := make([]any, len(raw))
		var issues []Issue
		for i, item := range raw {
			value, invalid := validate(item)
			out[i] = value
			issues = appendAt(issues, i, invalid)
		}
		return out, issues
	}
}

func fail(input any, kind, message string) (any, []Issue) {
	return nil, []Issue{{Type: kind, Message: message, Input: input}}
}

func text(minLength, maxLength int) check {
	return func(v any) (any, []Issue) {
		s, ok := v.(string)
		switch {
		case !ok:
			return fail(v, "string_type", "Input should be a valid string")
		case utf8.RuneCountInString(s) < minLength:
			return fail(v, "string_too_short", "String is too short")
		case maxLength >= 0 && utf8.RuneCountInString(s) > maxLength:
			return fail(v, "string_too_long", "String is too long")
		}
		return s, nil
	}
}

func stableID(v any) (any, []Issue) {
	value, issues := text(1, 128)(v)
	if s, ok := value.(string); ok && !validID(s) {
		return fail(v, "string_pattern_mismatch", "String should match the stable ID pattern")
	}
	return value, issues
}

func validID(s string) bool {
	for i, c := range s {
		if 'A' <= c && c <= 'Z' || 'a' <= c && c <= 'z' || '0' <= c && c <= '9' {
			continue
		}
		if i == 0 || !strings.ContainsRune("._:-", c) {
			return false
		}
	}
	return s != ""
}

func sha256Text(v any) (any, []Issue) {
	s, ok := v.(string)
	if !ok {
		return fail(v, "string_type", "Input should be a valid string")
	}
	if len(s) != 64 || strings.Trim(s, "0123456789abcdef") != "" {
		return fail(v, "string_pattern_mismatch", "String should be a lowercase SHA-256 hash")
	}
	return s, nil
}

func enum(choices ...string) check {
	return func(v any) (any, []Issue) {
		s, ok := v.(string)
		if !ok || !slices.Contains(choices, s) {
			return fail(v, "enum", "Input should be one of: "+strings.Join(choices, ", "))
		}
		return s, nil
	}
}

func version(v any) (any, []Issue) {
	if v == true {
		return int64(1), nil
	}
	if n, ok := numeric(v); ok && n == 1 {
		switch v.(type) {
		case string:
		default:
			return int64(1), nil
		}
	}
	return fail(v, "literal_error", "Input should be 1")
}

func numeric(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case int64:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(n), 64)
		return f, err == nil
	case bool:
		if n {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}

func number(minimum, maximum float64) check {
	return func(v any) (any, []Issue) {
		n, ok := numeric(v)
		switch {
		case !ok:
			return fail(v, "float_parsing", "Input should be a valid number")
		case math.IsNaN(n) || math.IsInf(n, 0):
			return fail(v, "finite_number", "Input should be a finite number")
		case n < minimum:
			return fail(v, "greater_than_equal", "Number is below its minimum")
		case n > maximum:
			return fail(v, "less_than_equal", "Number exceeds its maximum")
		}
		return n, nil
	}
}

// Bool parses the values accepted by Pydantic's non-strict bool.
func Bool(v any) (bool, bool) {
	if b, ok := v.(bool); ok {
		return b, true
	}
	if s, ok := v.(string); ok {
		switch strings.ToLower(s) {
		case "1", "on", "t", "true", "y", "yes":
			return true, true
		case "0", "off", "f", "false", "n", "no":
			return false, true
		}
		return false, false
	}
	n, ok := numeric(v)
	return n == 1, ok && (n == 0 || n == 1)
}

func boolean(v any) (any, []Issue) {
	b, ok := Bool(v)
	if !ok {
		return fail(v, "bool_parsing", "Input should be a valid boolean")
	}
	return b, nil
}

func awareTime(v any) (any, []Issue) {
	t, err := parseTime(v)
	if err != nil {
		return fail(v, "datetime_parsing", "Input should be a valid timezone-aware datetime")
	}
	return t.Truncate(time.Microsecond), nil
}

func parseTime(v any) (time.Time, error) {
	switch value := v.(type) {
	case time.Time:
		return value, nil
	case string:
		if t, err := parseTimeString(value); err == nil {
			return t, nil
		}
	case bool:
		return time.Time{}, errors.New("invalid datetime")
	}
	if n, ok := numeric(v); ok && math.Abs(n) < 253402300800000 {
		if math.Abs(n) > 20_000_000_000 {
			n /= 1000
		}
		seconds, fraction := math.Modf(n)
		result := time.Unix(int64(seconds), int64(math.Round(fraction*1e6))*1000).UTC()
		if result.Year() >= 1 && result.Year() <= 9999 {
			return result, nil
		}
	}
	return time.Time{}, errors.New("invalid datetime")
}

func parseTimeString(value string) (time.Time, error) {
	if len(value) >= 11 {
		value = strings.ReplaceAll(value, "z", "Z")
		switch value[10] {
		case ' ', '_', 't':
			value = value[:10] + "T" + value[11:]
		}
		// Pydantic accepts minutes without seconds and offsets without a colon.
		if len(value) > 16 && strings.ContainsRune("Z+-", rune(value[16])) {
			value = value[:16] + ":00" + value[16:]
		}
		if n := len(value); n >= 5 && strings.ContainsRune("+-", rune(value[n-5])) {
			value = value[:n-2] + ":" + value[n-2:]
		}
	}
	return time.Parse(time.RFC3339Nano, value)
}
