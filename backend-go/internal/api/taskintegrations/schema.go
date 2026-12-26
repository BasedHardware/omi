// Package taskintegrations defines the shared Python/Go task receipt contracts.
package taskintegrations

import (
	"encoding/json"
	"errors"
	"fmt"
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
	Context       Document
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
				issues = append(issues, Issue{Path: []any{f.name}, Type: "missing", Message: "Field required", Input: raw})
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
				issues = append(issues, Issue{Path: []any{name}, Type: "extra_forbidden", Message: "Extra inputs are not permitted", Input: value})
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
			return fail(input, "too_short", fmt.Sprintf("List should have at least %d item after validation, not %d", minItems, len(raw)))
		case maxItems >= 0 && len(raw) > maxItems:
			return fail(input, "too_long", fmt.Sprintf("List should have at most %d items after validation, not %d", maxItems, len(raw)))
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
			return fail(v, "string_too_short", fmt.Sprintf("String should have at least %d character", minLength))
		case maxLength >= 0 && utf8.RuneCountInString(s) > maxLength:
			return fail(v, "string_too_long", fmt.Sprintf("String should have at most %d characters", maxLength))
		}
		return s, nil
	}
}

func patternFailure(v any, pattern string) (any, []Issue) {
	return nil, []Issue{{Input: v, Type: "string_pattern_mismatch", Message: "String should match pattern '" + pattern + "'", Context: Document{"pattern": pattern}}}
}

func stableID(v any) (any, []Issue) {
	value, issues := text(1, 128)(v)
	if s, ok := value.(string); ok && !validID(s) {
		return patternFailure(v, "^[A-Za-z0-9][A-Za-z0-9._:-]*$")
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
		return patternFailure(v, "^[a-f0-9]{64}$")
	}
	return s, nil
}

func enum(choices ...string) check {
	return func(v any) (any, []Issue) {
		s, ok := v.(string)
		if !ok || !slices.Contains(choices, s) {
			last := len(choices) - 1
			return fail(v, "enum", "Input should be '"+strings.Join(choices[:last], "', '")+"' or '"+choices[last]+"'")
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
			if _, isString := v.(string); isString {
				return fail(v, "float_parsing", "Input should be a valid number, unable to parse string as a number")
			}
			return fail(v, "float_type", "Input should be a valid number")
		case math.IsNaN(n) || math.IsInf(n, 0):
			return fail(v, "finite_number", "Input should be a finite number")
		case n < minimum:
			return fail(v, "greater_than_equal", fmt.Sprintf("Input should be greater than or equal to %g", minimum))
		case n > maximum:
			return fail(v, "less_than_equal", fmt.Sprintf("Input should be less than or equal to %g", maximum))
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
		switch value := v.(type) {
		case string:
			if _, err := time.Parse(time.DateOnly, value); err == nil {
				return fail(v, "timezone_aware", "Input should have timezone info")
			}
			if _, err := parseTimeString(value + "Z"); err == nil {
				return fail(v, "timezone_aware", "Input should have timezone info")
			}
			reason := "unexpected extra characters at the end of the input"
			switch {
			case len(value) < 10:
				reason = "input is too short"
			case strings.Trim(value[:4], "0123456789") != "":
				reason = "invalid character in year"
			case value[4] != '-':
				reason = "invalid date separator, expected `-`"
			case value[5:7] < "01" || value[5:7] > "12":
				reason = "month value is outside expected range of 1-12"
			default:
				if _, err := time.Parse(time.DateOnly, value[:10]); err != nil {
					reason = "day value is outside expected range"
				}
			}
			return fail(v, "datetime_from_date_parsing", "Input should be a valid datetime or date, "+reason)
		case json.Number, float64, int64:
			return fail(v, "datetime_parsing", "Input should be a valid datetime")
		default:
			return fail(v, "datetime_type", "Input should be a valid datetime")
		}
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
	// Go normalizes +24:00 and +01:60, both invalid in Pydantic.
	if n := len(value); n >= 6 && (value[n-6] == '+' || value[n-6] == '-') && (value[n-5:n-3] > "23" || value[n-2:] > "59") {
		return time.Time{}, errors.New("invalid UTC offset")
	}
	return time.Parse(time.RFC3339Nano, value)
}
