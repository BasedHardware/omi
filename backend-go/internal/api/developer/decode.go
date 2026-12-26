package developer

import (
	"fmt"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type query struct {
	in     apix.Input
	issues []Document
}

func (q *query) text(name string) *string {
	values := q.in.Query(name)
	if len(values) == 0 {
		return nil
	}
	return &values[len(values)-1]
}

// FastAPI includes constraint context on bound and pattern failures.
func (q *query) add(issue apix.Issue, ctx Document) {
	detail := Document{"type": issue.Type, "loc": issue.Loc, "msg": issue.Msg, "input": issue.Input}
	if ctx != nil {
		detail["ctx"] = ctx
	}
	q.issues = append(q.issues, detail)
}

func (q *query) invalid(name, kind, value, message string, ctx Document) {
	q.add(apix.Issue{Type: kind, Loc: []any{"query", name}, Msg: message, Input: value}, ctx)
}

func (q *query) err() *apix.Error {
	if len(q.issues) == 0 {
		return nil
	}
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: q.issues}
}

func (q *query) integer(name string, fallback int) int {
	value := q.text(name)
	if value == nil {
		return fallback
	}
	n, issues := apix.QueryInt(q.in, name)
	for _, issue := range issues {
		q.add(issue, nil)
	}
	return n
}

func (q *query) bounded(name string, fallback, lo, hi int) int {
	before := len(q.issues)
	n := q.integer(name, fallback)
	if value := q.text(name); value != nil && len(q.issues) == before {
		switch {
		case n < lo:
			q.invalid(name, "greater_than_equal", *value, fmt.Sprintf("Input should be greater than or equal to %d", lo), Document{"ge": lo})
		case n > hi:
			q.invalid(name, "less_than_equal", *value, fmt.Sprintf("Input should be less than or equal to %d", hi), Document{"le": hi})
		}
	}
	return n
}

func (q *query) boolean(name string) *bool {
	value := q.text(name)
	if value == nil {
		return nil
	}
	v, issues := apix.QueryBool(q.in, name)
	for _, issue := range issues {
		q.add(issue, nil)
	}
	if len(issues) > 0 {
		return nil
	}
	return &v
}

func (q *query) timestamp(name string) *time.Time {
	value := q.text(name)
	if value == nil {
		return nil
	}
	if stamp, ok := parseInstant(*value); ok {
		utc := stamp.UTC()
		return &utc
	}
	reason := dateReason(*value)
	q.invalid(name, "datetime_from_date_parsing", *value, "Input should be a valid datetime or date, "+reason, Document{"error": reason})
	return nil
}

func parseInstant(s string) (time.Time, bool) {
	if n, err := strconv.ParseFloat(s, 64); err == nil && strings.Trim(s, "0123456789+-.") == "" {
		if math.Abs(n) > 2e10 {
			n /= 1000
		}
		sec, frac := math.Modf(n)
		at := time.Unix(int64(sec), int64(math.Round(frac*1e6))*1000).UTC()
		return at, at.Year() > 0 && at.Year() <= 9999
	}
	if len(s) > 10 && strings.ContainsAny(s[10:11], " t_") {
		s = s[:10] + "T" + s[11:]
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if at, err := time.Parse(layout, s); err == nil && at.Year() > 0 {
			return at.Truncate(time.Microsecond), true
		}
	}
	return time.Time{}, false
}

func dateReason(s string) string {
	switch {
	case len(s) < 10:
		return "input is too short"
	case strings.Trim(s[:4], "0123456789") != "":
		return "invalid character in year"
	case s[4] != '-' || s[7] != '-':
		return "invalid date separator, expected `-`"
	case strings.Trim(s[5:7], "0123456789") != "":
		return "invalid character in month"
	case strings.Trim(s[8:10], "0123456789") != "":
		return "invalid character in day"
	case s[5:7] < "01" || s[5:7] > "12":
		return "month value is outside expected range of 1-12"
	}
	if _, err := time.Parse(time.DateOnly, s[:10]); err != nil {
		return "day value is outside expected range"
	}
	return "unexpected extra characters at the end of the input"
}

func (q *query) day(name string) string {
	value := q.text(name)
	if value == nil {
		return ""
	}
	if !dayShape(*value) {
		const pattern = "^\\d{4}-\\d{2}-\\d{2}$"
		q.invalid(name, "string_pattern_mismatch", *value, "String should match pattern '"+pattern+"'", Document{"pattern": pattern})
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
	at, ok := strptimeDate(*value)
	if !ok {
		return nil, badRequest(fmt.Sprintf("Invalid %s format: '%s'. Expected YYYY-MM-DD.", field, *value))
	}
	return &at, nil
}

// strptimeYMD is CPython's _strptime pattern for "%Y-%m-%d": \d is any decimal digit, the
// alternatives are tried in order, and the whole value must be consumed.
var strptimeYMD = regexp.MustCompile(`^(\p{Nd}{4})-(1[0-2]|0[1-9]|[1-9])-(3[01]|[12]\p{Nd}|0[1-9]|[1-9]| [1-9])`)

// strptimeDate is datetime.strptime(value, "%Y-%m-%d") at UTC midnight
// (utils/mcp_data.py:15-26): "2026-1-2" and "2026-01- 2" are dates, "2026-02-30" is not.
func strptimeDate(value string) (time.Time, bool) {
	m := strptimeYMD.FindStringSubmatch(value)
	if m == nil || len(m[0]) != len(value) {
		return time.Time{}, false
	}
	year, month, day := decimal(m[1]), decimal(m[2]), decimal(strings.TrimSpace(m[3]))
	at := time.Date(year, time.Month(month), day, 0, 0, 0, 0, time.UTC)
	if year < 1 || at.Day() != day || at.Month() != time.Month(month) {
		return time.Time{}, false
	}
	return at, true
}

// decimal is int() of decimal digits from any script: Unicode lays each script's digits out
// as runs of ten from zero.
func decimal(digits string) int {
	n := 0
	for _, r := range digits {
		zero := r
		for unicode.IsDigit(zero - 1) {
			zero--
		}
		n = n*10 + int(r-zero)%10
	}
	return n
}

func decodeActions(in apix.Input) (PageQuery, *apix.Error) {
	q := query{in: in}
	completed := q.boolean("completed")
	start, end := q.timestamp("start_date"), q.timestamp("end_date")
	page := q.page(100, 1000)
	page.Conversation, page.Completed = q.text("conversation_id"), completed
	page.Start, page.End = start, end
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
	start, end := q.timestamp("start_date"), q.timestamp("end_date")
	page := q.page(25, 200)
	page.Start, page.End = start, end
	page.IncludeText = trueValue(q.boolean("include_transcript"))
	page.Cursor, page.Categories = q.text("cursor"), q.categories()
	if folder := q.text("folder_id"); folder != nil {
		page.FolderID = *folder
		if *folder == "" {
			q.invalid("folder_id", "string_too_short", *folder, "String should have at least 1 character", Document{"min_length": 1})
		}
	}
	page.Starred = q.boolean("starred")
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
