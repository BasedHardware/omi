package conversations

import (
	"context"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Filter carries admitted conversation query predicates.
type Filter struct {
	Now                        time.Time
	Limit, Offset              int
	Folder                     string
	Sources, Statuses          []string
	Start, End                 *time.Time
	Starred                    *bool
	IncludeDiscarded, HideHome bool
	// FolderSet reports folder_id present, even empty: Python's hidden-row count filters on
	// it then, while its base count ignores an empty one.
	FolderSet bool
	// NaiveStart and NaiveEnd report a bound given without an offset. Python compares such a
	// bound with stored timestamps in its hidden-row count, and raises.
	NaiveStart, NaiveEnd bool
}

// Page is the result and storage progress of one scan.
type Page struct {
	Rows []Detail
	// NextCursor is Python's signed X-Omi-Next-Cursor for the page's last scanned row.
	NextCursor string
	Scanned    int
	More       bool
}

// DayCount is a hidden-row count for one local day.
type DayCount struct {
	Date  string `json:"date"`
	Count int    `json:"count"`
}

// NoiseCounts is a bounded total and its day buckets.
type NoiseCounts struct {
	Days      []DayCount
	Total     int
	Truncated bool
}

// NoiseQuery defines the closed interval and local timezone.
type NoiseQuery struct {
	Start, End time.Time
	Zone       *time.Location
}

type collectionReader interface {
	List(context.Context, apix.Call, Filter) (Page, error)
	Count(context.Context, apix.Call, Filter) (int, error)
	NoiseCounts(context.Context, apix.Call, NoiseQuery) (NoiseCounts, error)
}

const invalidFilter apix.Reason = "conversation_invalid_filter"

// Request headers that change Python's answer for a list shape this unit does not serve.
const (
	homeModeHeader       = "X-Omi-Home-Page-Mode"
	listTranscriptHeader = "X-Omi-Home-List-Transcript"
)

// capturePoll admits only the capture screen's poll: statuses=in_progress and limit=1, each once;
// offset absent or 0; include_discarded absent or false; no other filter, no cursor and no Home
// negotiation header. Every other list shape stays on Python, so the unit refuses it instead of
// serving a page Python would not.
func capturePoll(in apix.Input) *apix.Error {
	exact := func(name, value string, optional bool) bool {
		values := in.Query(name)
		return optional && len(values) == 0 || len(values) == 1 && values[0] == value
	}
	ok := exact("statuses", "in_progress", false) && exact("limit", "1", false) &&
		exact("offset", "0", true) && exact("include_discarded", "false", true)
	for _, name := range []string{"cursor", "sources", "start_date", "end_date", "folder_id", "starred"} {
		ok = ok && len(in.Query(name)) == 0
	}
	for _, name := range []string{homeModeHeader, listTranscriptHeader} {
		ok = ok && in.Header(name) == ""
	}
	if !ok {
		return &apix.Error{Status: 503, Reason: unavailable, Detail: "Conversation projection unavailable"}
	}
	return nil
}

func decodeCapturePoll(in apix.Input) (Filter, *apix.Error) {
	if refused := capturePoll(in); refused != nil {
		return Filter{}, refused
	}
	return decodeFilter(true)(in)
}

func badFilter(detail string) *apix.Error {
	return &apix.Error{Status: 400, Reason: invalidFilter, Detail: detail}
}

func queryValue(in apix.Input, name string) (string, bool) {
	values := in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

func queryList(in apix.Input, name string) []string {
	raw, _ := queryValue(in, name)
	var result []string
	for value := range strings.SplitSeq(raw, ",") {
		if value = strings.TrimSpace(value); value != "" {
			result = append(result, value)
		}
	}
	return result
}

func queryError(field, kind, message, input string) *apix.Error {
	return apix.Invalid(apix.Issue{Loc: []any{"query", field}, Type: kind, Msg: message, Input: input})
}

func queryBool(in apix.Input, name string) (*bool, *apix.Error) {
	raw, exists := queryValue(in, name)
	if !exists {
		return nil, nil
	}
	switch strings.ToLower(raw) {
	case "1", "true", "t", "yes", "y", "on":
		return new(true), nil
	case "0", "false", "f", "no", "n", "off":
		return new(false), nil
	default:
		return nil, queryError(name, "bool_parsing", "Input should be a valid boolean, unable to interpret input", raw)
	}
}

func queryDate(in apix.Input, name string, required bool) (*time.Time, *apix.Issue) {
	raw, exists := queryValue(in, name)
	if !exists {
		if required {
			return nil, &apix.Issue{Loc: []any{"query", name}, Type: "missing", Msg: "Field required"}
		}
		return nil, nil
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", time.DateTime, time.DateOnly} {
		if stamp, err := time.Parse(layout, raw); err == nil {
			return new(stamp.UTC()), nil
		}
	}
	return nil, &apix.Issue{Loc: []any{"query", name}, Type: "datetime_from_date_parsing", Msg: "Input should be a valid datetime or date", Input: raw}
}

// naiveDate reports a date given without an offset, which Python parses as a naive datetime.
func naiveDate(in apix.Input, name string) bool {
	raw, exists := queryValue(in, name)
	if !exists {
		return false
	}
	_, err := time.Parse(time.RFC3339Nano, raw)
	return err != nil
}

func queryDates(in apix.Input, required bool) (*time.Time, *time.Time, *apix.Error) {
	start, first := queryDate(in, "start_date", required)
	end, last := queryDate(in, "end_date", required)
	var issues []apix.Issue
	for _, issue := range []*apix.Issue{first, last} {
		if issue != nil {
			issues = append(issues, *issue)
		}
	}
	if len(issues) > 0 {
		return nil, nil, apix.Invalid(issues...)
	}
	return start, end, nil
}

func queryInt(in apix.Input, name string, def, minValue, maxValue int) (int, *apix.Error) {
	raw, exists := queryValue(in, name)
	if !exists {
		return def, nil
	}
	n, err := strconv.Atoi(raw)
	if err != nil {
		return 0, queryError(name, "int_parsing", "Input should be a valid integer, unable to parse string as an integer", raw)
	}
	if n < minValue {
		message := "Input should be greater than or equal to " + strconv.Itoa(minValue)
		return 0, rangeError(name, raw, "ge", "greater_than_equal", message, minValue)
	}
	if maxValue > 0 && n > maxValue {
		message := "Input should be less than or equal to " + strconv.Itoa(maxValue)
		return 0, rangeError(name, raw, "le", "less_than_equal", message, maxValue)
	}
	return n, nil
}

func rangeError(name, raw, bound, kind, message string, value int) *apix.Error {
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: []any{map[string]any{
		"type": kind, "loc": []string{"query", name}, "msg": message, "input": raw, "ctx": map[string]int{bound: value},
	}}}
}

func decodeFilter(list bool) func(apix.Input) (Filter, *apix.Error) {
	return func(in apix.Input) (Filter, *apix.Error) {
		f := Filter{Sources: queryList(in, "sources"), Statuses: queryList(in, "statuses")}
		if list {
			limit, offset, issue := queryPage(in)
			if issue != nil {
				return f, issue
			}
			f.Limit, f.Offset = limit, offset
		}
		discarded, issue := queryBool(in, "include_discarded")
		if issue != nil {
			return f, issue
		}
		f.IncludeDiscarded = discarded != nil && *discarded
		if f.Starred, issue = queryBool(in, "starred"); issue != nil {
			return f, issue
		}
		if f.Start, f.End, issue = queryDates(in, false); issue != nil {
			return f, issue
		}
		f.Folder, f.FolderSet = queryValue(in, "folder_id")
		f.NaiveStart, f.NaiveEnd = naiveDate(in, "start_date"), naiveDate(in, "end_date")
		f.HideHome = hideHome(in, f, list)
		if list && len(f.Statuses) == 0 {
			f.Statuses = []string{"processing", "completed"}
		}
		return f, validateFilter(f, list)
	}
}

func hideHome(in apix.Input, f Filter, list bool) bool {
	if f.IncludeDiscarded || f.Starred != nil || f.Folder != "" {
		return false
	}
	if !list {
		return len(f.Sources) == 0 && len(f.Statuses) == 0 && f.Start == nil && f.End == nil
	}
	// A date range alone is a Home drill-in, as is an explicit default status list.
	statuses, _ := queryValue(in, "statuses")
	sources, _ := queryValue(in, "sources")
	return sources == "" && (statuses == "" || statuses == "processing,completed")
}

func queryPage(in apix.Input) (int, int, *apix.Error) {
	limit, issue := queryInt(in, "limit", 100, 1, 1000)
	if issue != nil {
		return 0, 0, issue
	}
	offset, issue := queryInt(in, "offset", 0, 0, 0)
	return limit, offset, issue
}

func validateFilter(f Filter, list bool) *apix.Error {
	if f.Start != nil && f.End != nil && f.Start.After(*f.End) {
		return badFilter("start_date must be earlier than or equal to end_date")
	}
	// List reports incompatible filters first. Count reports size limits first.
	incompatible := len(f.Sources) > 1 && len(f.Statuses) > 1
	if !list || !incompatible {
		if len(f.Statuses) > 20 {
			return badFilter("statuses accepts at most 20 values")
		}
		if len(f.Sources) > 20 {
			return badFilter("sources accepts at most 20 values")
		}
	}
	if incompatible {
		return badFilter("multiple sources cannot be combined with multiple statuses")
	}
	return nil
}

func decodeNoise(in apix.Input) (NoiseQuery, *apix.Error) {
	var q NoiseQuery
	start, end, issue := queryDates(in, true)
	if issue != nil {
		return q, issue
	}
	if start.After(*end) || end.Sub(*start) > 31*24*time.Hour {
		return q, badFilter("start_date and end_date must define a window of at most 31 days")
	}
	name, exists := queryValue(in, "tz")
	if !exists {
		name = "UTC"
	}
	zone, err := time.LoadLocation(name)
	if err != nil || name == "" || name == "Local" {
		return q, badFilter("tz must be a valid IANA timezone")
	}
	return NoiseQuery{Start: *start, End: *end, Zone: zone}, nil
}

func collectionRoutes(reader collectionReader, policy apix.Policy, clk clock.Clock) []apix.Route {
	counts := policy
	counts.Effect = apix.EffectPureRead
	// Go answers locked rows as locked and records no activity, so the list is a pure read.
	list := counts
	list.Headers = []string{homeModeHeader, listTranscriptHeader}
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/conversations", Policy: list, Handle: apix.Typed(decodeCapturePoll,
			func(ctx context.Context, call apix.Call, f Filter) (Page, error) {
				f.Now = clk.Now()
				page, err := reader.List(ctx, call, f)
				return page, responseError(err)
			}, func(page Page) apix.Output {
				now := clk.Now()
				rows := make([]map[string]any, 0, len(page.Rows))
				for _, row := range page.Rows {
					rows = append(rows, RenderPage(row, now))
				}
				header := map[string]string{
					"X-Omi-Conversation-Page-Size": strconv.Itoa(page.Scanned),
					"X-Omi-Has-More":               strconv.FormatBool(page.More),
				}
				if page.More && page.NextCursor != "" {
					header["X-Omi-Next-Cursor"] = page.NextCursor
				}
				return apix.Output{Body: rows, Header: header}
			})},
		{Method: "GET", Pattern: "/v1/conversations/count", Policy: counts, Handle: apix.Typed(decodeFilter(false),
			func(ctx context.Context, call apix.Call, f Filter) (map[string]any, error) {
				f.Now = clk.Now()
				count, err := reader.Count(ctx, call, f)
				return map[string]any{"count": count, "sources": f.Sources}, responseError(err)
			}, jsonOutput)},
		{Method: "GET", Pattern: "/v1/conversations/hidden-noise-counts", Policy: counts, Handle: apix.Typed(decodeNoise,
			func(ctx context.Context, call apix.Call, q NoiseQuery) (map[string]any, error) {
				counts, err := reader.NoiseCounts(ctx, call, q)
				return map[string]any{"days": counts.Days, "total": counts.Total, "truncated": counts.Truncated,
					"start_date": wireTime(q.Start), "end_date": wireTime(q.End), "tz": q.Zone.String()}, responseError(err)
			}, jsonOutput)},
	}
}

func jsonOutput[T any](body T) apix.Output { return apix.Output{Body: body} }
