package developer

import (
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type query struct {
	in     apix.Input
	issues []apix.Issue
}

func (q *query) text(name string) *string {
	values := q.in.Query(name)
	if len(values) == 0 {
		return nil
	}
	return &values[len(values)-1]
}

func (q *query) invalid(name, kind string, value string) {
	message := map[string]string{
		"int_parsing":        "Input should be a valid integer, unable to parse string as an integer",
		"greater_than_equal": "Input is below the minimum", "less_than_equal": "Input exceeds the maximum",
		"bool_parsing":               "Input should be a valid boolean, unable to interpret input",
		"datetime_from_date_parsing": "Input should be a valid datetime or date",
		"string_pattern_mismatch":    "Input should be a date in YYYY-MM-DD format",
		"string_too_short":           "String should have at least 1 character",
	}[kind]
	q.issues = append(q.issues, apix.Issue{Type: kind, Loc: []any{"query", name}, Msg: message, Input: value})
}

func (q *query) err() *apix.Error {
	if len(q.issues) == 0 {
		return nil
	}
	return apix.Invalid(q.issues...)
}

func (q *query) integer(name string, fallback int) int {
	value := q.text(name)
	if value == nil {
		return fallback
	}
	n, err := strconv.Atoi(*value)
	if err != nil {
		q.invalid(name, "int_parsing", *value)
	}
	return n
}

func (q *query) bounded(name string, fallback, lo, hi int) int {
	before := len(q.issues)
	n := q.integer(name, fallback)
	if value := q.text(name); value != nil && len(q.issues) == before {
		switch {
		case n < lo:
			q.invalid(name, "greater_than_equal", *value)
		case n > hi:
			q.invalid(name, "less_than_equal", *value)
		}
	}
	return n
}

func (q *query) boolean(name string) *bool {
	value := q.text(name)
	if value == nil {
		return nil
	}
	switch strings.ToLower(*value) {
	case "true", "1", "on", "yes", "t", "y":
		value := true
		return &value
	case "false", "0", "off", "no", "f", "n":
		value := false
		return &value
	default:
		q.invalid(name, "bool_parsing", *value)
		return nil
	}
}

func (q *query) timestamp(name string) *time.Time {
	value := q.text(name)
	if value == nil {
		return nil
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05", time.DateOnly} {
		if stamp, err := time.Parse(layout, *value); err == nil {
			utc := stamp.UTC()
			return &utc
		}
	}
	q.invalid(name, "datetime_from_date_parsing", *value)
	return nil
}

func (q *query) day(name string) string {
	value := q.text(name)
	if value == nil {
		return ""
	}
	if !dayShape(*value) {
		q.invalid(name, "string_pattern_mismatch", *value)
	}
	return *value
}

func dayShape(value string) bool {
	if len(value) != len(time.DateOnly) {
		return false
	}
	for i, c := range value {
		if i == 4 || i == 7 {
			if c != '-' {
				return false
			}
		} else if c < '0' || c > '9' {
			return false
		}
	}
	return true
}

func (q *query) page(fallback, ceiling int) PageQuery {
	return PageQuery{Limit: min(ceiling, max(1, q.integer("limit", fallback))), Offset: max(0, q.integer("offset", 0))}
}

func (q *query) categories() []string {
	var categories []string
	if raw := q.text("categories"); raw != nil {
		for category := range strings.SplitSeq(*raw, ",") {
			if category = strings.TrimSpace(category); category != "" {
				categories = append(categories, category)
			}
		}
	}
	return categories
}

func decodeSummaries(in apix.Input) (SummaryQuery, *apix.Error) {
	q := query{in: in}
	return SummaryQuery{
		Limit: q.bounded("limit", 30, 1, 100), Offset: q.bounded("offset", 0, 0, math.MaxInt),
		Start: q.day("start_date"), End: q.day("end_date"),
	}, q.err()
}

func decodeScreen(in apix.Input) (ScreenQuery, *apix.Error) {
	q := query{in: in}
	out := ScreenQuery{Limit: q.bounded("limit", 100, 1, 1000), App: q.text("app"), Cursor: q.text("cursor")}
	if issue := q.err(); issue != nil {
		return ScreenQuery{}, issue
	}
	start, refusal := screenDate(q.text("start_date"), "start_date")
	if refusal != nil {
		return ScreenQuery{}, refusal
	}
	end, refusal := screenDate(q.text("end_date"), "end_date")
	if refusal != nil {
		return ScreenQuery{}, refusal
	}
	out.Start = start
	if end != nil {
		bound := end.Add(24*time.Hour - time.Microsecond)
		out.End = &bound
	}
	return out, nil
}

func screenDate(value *string, field string) (*time.Time, *apix.Error) {
	if value == nil || *value == "" {
		return nil, nil
	}
	at, err := time.Parse(time.DateOnly, *value)
	if err != nil {
		return nil, badRequest(fmt.Sprintf("Invalid %s format: '%s'. Expected YYYY-MM-DD.", field, *value))
	}
	return &at, nil
}

func decodeActions(in apix.Input) (PageQuery, *apix.Error) {
	q := query{in: in}
	page := q.page(100, 1000)
	page.Conversation, page.Completed = q.text("conversation_id"), q.boolean("completed")
	page.Start, page.End = q.timestamp("start_date"), q.timestamp("end_date")
	return page, q.err()
}

func decodeMemories(in apix.Input) (PageQuery, *apix.Error) {
	q := query{in: in}
	page := q.page(25, 1000)
	page.Categories = q.categories()
	return page, q.noSearch()
}

func decodeConversations(in apix.Input) (PageQuery, *apix.Error) {
	q := query{in: in}
	page := q.page(25, 200)
	page.IncludeText = trueValue(q.boolean("include_transcript"))
	page.Start, page.End = q.timestamp("start_date"), q.timestamp("end_date")
	page.Starred, page.Cursor, page.Categories = q.boolean("starred"), q.text("cursor"), q.categories()
	if folder := q.text("folder_id"); folder != nil {
		page.FolderID = *folder
		if *folder == "" {
			q.invalid("folder_id", "string_too_short", *folder)
		}
	}
	return page, q.noSearch()
}

func (q *query) noSearch() *apix.Error {
	if issue := q.err(); issue != nil {
		return issue
	}
	if q.text("query") != nil {
		return badRequest("Unknown query parameter. List routes do not search; use the /search route.")
	}
	return nil
}

func trueValue(v *bool) bool { return v != nil && *v }
