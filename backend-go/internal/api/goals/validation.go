package goals

import (
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func issue(kind, where, name string, value any) *apix.Error {
	loc := []any{where}
	if name != "" {
		loc = append(loc, name)
	}
	v := apix.Issue{Type: kind, Loc: loc, Msg: "Invalid value", Input: value}
	switch kind {
	case "float_parsing":
		v.Msg = "Input should be a valid number, unable to parse string as a number"
	case "enum":
		if name != "kind" && name != "status" {
			break
		}
		expected := "'background', 'focused', 'paused', 'achieved' or 'abandoned'"
		if name == "kind" {
			expected = "'evidence', 'metric_update', 'milestone' or 'status_change'"
		}
		v.Msg = "Input should be " + expected
		v.Context = map[string]any{"expected": expected}
	case "string_pattern_mismatch":
		const pattern = "^[A-Za-z0-9][A-Za-z0-9._:-]*$"
		v.Msg = "String should match pattern '" + pattern + "'"
		v.Context = map[string]any{"pattern": pattern}
	case "missing":
		v.Msg = "Field required"
	case "model_attributes_type":
		v.Msg = "Input should be a valid dictionary or object to extract fields from"
	case "string_type":
		v.Msg = "Input should be a valid string"
	case "string_too_short":
		v.Msg = "String should have at least 1 character"
		v.Context = map[string]any{"min_length": 1}
	}
	return apix.Invalid(v)
}

func canonicalHeaders(in apix.Input) (string, int64, []apix.Issue) {
	key := in.Header("Idempotency-Key")
	raw := generationText(in.Header("X-Account-Generation"))
	var issues []apix.Issue
	for _, name := range []string{"Idempotency-Key", "X-Account-Generation"} {
		if in.Header(name) == "" && (in.HeaderValues == nil || len(in.HeaderValues(name)) == 0) {
			issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"header", name}, Msg: "Field required"})
		}
	}
	if key == "" && in.HeaderValues != nil && len(in.HeaderValues("Idempotency-Key")) > 0 {
		issues = append(issues, apix.Issue{Type: "string_too_short", Loc: []any{"header", "Idempotency-Key"}, Msg: "String should have at least 1 character", Input: key, Context: map[string]any{"min_length": 1}})
	}
	if utf8.RuneCountInString(key) > 256 {
		issues = append(issues, apix.Issue{Type: "string_too_long", Loc: []any{"header", "Idempotency-Key"}, Msg: "String should have at most 256 characters", Input: key, Context: map[string]any{"max_length": 256}})
	}
	var generation int
	if raw != "" || (in.HeaderValues != nil && len(in.HeaderValues("X-Account-Generation")) > 0) {
		n, problems := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{raw} }}, "X-Account-Generation")
		generation = n
		for _, v := range problems {
			v.Loc[0] = "header"
			issues = append(issues, v)
		}
		if n < 0 {
			issues = append(issues, apix.Issue{Type: "greater_than_equal", Loc: []any{"header", "X-Account-Generation"}, Msg: "Input should be greater than or equal to 0", Input: raw, Context: map[string]any{"ge": 0}})
		}
	}
	return key, int64(generation), issues
}

func tooLong(name, value string, limit int) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "string_too_long", Loc: []any{"body", name}, Msg: "String should have at most " + strconv.Itoa(limit) + " characters", Input: value, Context: map[string]any{"max_length": limit}})
}

func validateTitle(f Document, create bool) *apix.Error {
	raw, ok := f["title"]
	if !ok {
		if create {
			return issue("missing", "body", "title", f)
		}
		return nil
	}
	if raw == "" {
		return issue("string_too_short", "body", "title", raw)
	}
	if raw == nil && !create {
		return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body"}, Msg: "Value error, title cannot be null", Input: f, Context: map[string]any{"error": map[string]any{}}})
	}
	return nil
}

// Starlette decodes raw HTTP header bytes as Latin-1.
func generationText(raw string) string {
	var b strings.Builder
	for i := range len(raw) {
		b.WriteRune(rune(raw[i]))
	}
	return b.String()
}
