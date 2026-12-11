package mcprest

import (
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type query struct {
	in     apix.Input
	issues []map[string]any
}

func (q *query) last(name string) *string {
	values := q.in.Query(name)
	if len(values) == 0 {
		return nil
	}
	return &values[len(values)-1]
}

func (q *query) issue(name, kind, message, input string) {
	q.issues = append(q.issues, map[string]any{"type": kind, "loc": []string{"query", name}, "msg": message, "input": input})
}

// Date errors carry Pydantic's ctx.error, which apix.Issue does not expose.
func (q *query) invalid() *apix.Error {
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: q.issues}
}

func (q *query) flag(name string) *bool {
	raw := q.last(name)
	if raw == nil {
		return nil
	}
	var flag bool
	switch strings.ToLower(*raw) {
	case "1", "true", "t", "yes", "y", "on":
		flag = true
	case "0", "false", "f", "no", "n", "off":
	default:
		q.issue(name, "bool_parsing", "Input should be a valid boolean, unable to interpret input", *raw)
		return nil
	}
	return &flag
}

func (q *query) integer(name string, fallback int) int {
	raw := q.last(name)
	if raw == nil {
		return fallback
	}
	text := strings.TrimSpace(*raw)
	// Pydantic also accepts decimal strings whose fractional digits are all zero.
	if whole, frac, found := strings.Cut(text, "."); found && frac != "" && strings.Trim(frac, "0") == "" {
		text = whole
	}
	if whole, ok := integerDigits(text); ok {
		if value, err := strconv.ParseInt(whole, 10, 64); err == nil {
			return int(value)
		}
	}
	q.issue(name, "int_parsing", "Input should be a valid integer, unable to parse string as an integer", *raw)
	return 0
}

func integerDigits(text string) (string, bool) {
	for i := 0; i < len(text); i++ {
		if text[i] != '_' {
			continue
		}
		if i == 0 || i+1 == len(text) || !decimalDigit(text[i-1]) || !decimalDigit(text[i+1]) {
			return "", false
		}
	}
	return strings.ReplaceAll(text, "_", ""), true
}

func decimalDigit(b byte) bool { return b >= '0' && b <= '9' }

func (q *query) datetime(name string) *rules.DateTime {
	raw := q.last(name)
	if raw == nil {
		return nil
	}
	value, ok := rules.ParseDateTime(*raw)
	if !ok {
		reason := dateError(*raw)
		kind, prefix := "datetime_from_date_parsing", "Input should be a valid datetime or date, "
		if reason == "year 0 is out of range" {
			kind, prefix = "datetime_parsing", "Input should be a valid datetime, "
		}
		q.issue(name, kind, prefix+reason, *raw)
		q.issues[len(q.issues)-1]["ctx"] = map[string]string{"error": reason}
		return nil
	}
	return &value
}

// Pydantic retries a failed datetime as a calendar date and reports that error.
func dateError(s string) string {
	const separator = "invalid date separator, expected `-`"
	switch {
	case len(s) < 10:
		return "input is too short"
	case strings.Trim(s[:4], "0123456789") != "":
		return "invalid character in year"
	case s[4] != '-':
		return separator
	case strings.Trim(s[5:7], "0123456789") != "":
		return "invalid character in month"
	case s[7] != '-':
		return separator
	case strings.Trim(s[8:10], "0123456789") != "":
		return "invalid character in day"
	case s[5:7] < "01" || s[5:7] > "12":
		return "month value is outside expected range of 1-12"
	}
	if _, err := time.Parse("2006-01-02", s[:10]); err != nil {
		return "day value is outside expected range"
	}
	if s[:4] == "0000" {
		if _, ok := rules.ParseDateTime("2000" + s[4:]); ok {
			return "year 0 is out of range"
		}
	}
	return "unexpected extra characters at the end of the input"
}

type actionQuery struct {
	completed            *bool
	dueStart, dueEnd     *rules.DateTime
	limit, offset        int
	cursor, updatedSince *string
}

func (q *query) action() actionQuery {
	return actionQuery{
		completed: q.flag("completed"), dueStart: q.datetime("due_start_date"), dueEnd: q.datetime("due_end_date"),
		limit: max(1, min(q.integer("limit", 100), 500)), offset: max(0, q.integer("offset", 0)),
		cursor: q.last("cursor"), updatedSince: q.last("updated_since"),
	}
}

func parseSince(input string) (rules.DateTime, error) {
	if rules.Strip(input) == "" {
		return rules.DateTime{}, badRequest("Invalid updated_since format: empty value. Expected ISO 8601 with a timezone offset.")
	}
	since, ok := rules.ParseISO(strings.ReplaceAll(input, "Z", "+00:00"))
	if !ok {
		return rules.DateTime{}, badRequest("Invalid updated_since format: '%s'. Expected ISO 8601.", input)
	}
	if !since.Aware {
		return rules.DateTime{}, badRequest("Invalid updated_since format: '%s'. Expected ISO 8601 with an explicit timezone offset.", input)
	}
	return since, nil
}
