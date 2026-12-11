package mcprest

import (
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type query struct {
	in     apix.Input
	issues []apix.Issue
}

func (q *query) last(name string) *string {
	values := q.in.Query(name)
	if len(values) == 0 {
		return nil
	}
	return &values[len(values)-1]
}

func (q *query) issue(name, kind, message, input string) {
	q.issues = append(q.issues, apix.Issue{Type: kind, Loc: []any{"query", name}, Msg: message, Input: input})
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
		q.issue(name, "datetime_from_date_parsing", "Input should be a valid datetime or date", *raw)
		return nil
	}
	return &value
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
	if strings.TrimSpace(input) == "" {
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
