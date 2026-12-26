package conversations

import (
	"context"
	"encoding/json"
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
	// The list page's request beyond the shared predicates (get_conversations).
	// SourcesSent: the raw sources parameter is non-empty. StartNaive/EndNaive: the date had
	// no UTC offset. Cursor is the raw cursor parameter, nil when absent. HomeMode, Platform
	// and Compact are the X-Omi-Home-Page-Mode, X-App-Platform and
	// X-Omi-Home-List-Transcript: 1 headers. Unsupported names why Go does not answer this
	// request as Python does; the store counts it and the request stays on Python.
	SourcesSent, StartNaive, EndNaive, Compact bool
	Cursor                                     *string
	HomeMode, Platform, Unsupported            string
	// FolderSet reports folder_id present, even empty: Python's hidden-row count filters on
	// it then, while its base count ignores an empty one.
	FolderSet bool
}

// Page is the result and storage progress of one scan.
type Page struct {
	Rows    []Detail
	Scanned int
	More    bool
}

// ListPage is one served list page: the rows already encoded as Python's response body, and
// the inputs of its page headers. The unit never sees the rows' read model.
type ListPage struct {
	Body       json.RawMessage
	PageSize   int
	HasMore    bool
	NextCursor string
	Truncated  bool
	// HomeMode is the X-Omi-Home-Page-Mode answer ("legacy" or "indexed"), empty when the
	// request sent no recognised mode.
	HomeMode string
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
	// ListPage serves a list page through the conversation read components.
	ListPage(context.Context, apix.Call, Filter) (ListPage, error)
	Count(context.Context, apix.Call, Filter) (int, error)
	NoiseCounts(context.Context, apix.Call, NoiseQuery) (NoiseCounts, error)
}

const invalidFilter apix.Reason = "conversation_invalid_filter"

// Request headers that change Python's answer on the list.
const (
	homeModeHeader       = "X-Omi-Home-Page-Mode"
	listTranscriptHeader = "X-Omi-Home-List-Transcript"
	platformHeader       = "X-App-Platform"
	versionHeader        = "X-App-Version"
)

// Reasons the list decode leaves a request on Python.
const (
	// ReasonQueryInvalid is reserved for the list store’s refusal metrics.
	ReasonQueryInvalid = "query_invalid"
	// ReasonDateOffset is a date with a UTC offset other than zero; Python keeps the offset in the
	// cursor scope (str(datetime)), Go does not.
	ReasonDateOffset = "date_offset"
)

// decodeList is get_conversations' parameter handling (routers/conversations.py): Python's
// statuses default and split, the raw sources and cursor, and the Home headers. A request Go
// cannot answer as Python does is marked Unsupported for the store to count.
func decodeList(in apix.Input) (Filter, *apix.Error) {
	f := Filter{Sources: queryList(in, "sources")}
	if issue := decodePredicates(in, &f, true); issue != nil {
		return f, issue
	}
	if f.Start != nil && !f.StartNaive && f.Start.Location() != time.UTC || f.End != nil && !f.EndNaive && f.End.Location() != time.UTC {
		f.Unsupported = ReasonDateOffset
	}
	if f.Unsupported != "" {
		return f, nil
	}
	f.Folder, _ = queryValue(in, "folder_id")
	statuses, _ := queryValue(in, "statuses")
	if statuses == "" {
		statuses = "processing,completed"
	}
	// status_filter = statuses.split(","): no strip, empty parts kept.
	f.Statuses = strings.Split(statuses, ",")
	sources, _ := queryValue(in, "sources")
	f.SourcesSent = sources != ""
	f.HideHome = hideHome(in, f, true)
	if cursor, sent := queryValue(in, "cursor"); sent {
		f.Cursor = &cursor
	}
	f.HomeMode, f.Platform = in.Header(homeModeHeader), in.Header(platformHeader)
	f.Compact = in.Header(listTranscriptHeader) == "1"
	if f.Start != nil && f.End != nil && f.Start.After(*f.End) {
		return f, badFilter("start_date must be earlier than or equal to end_date")
	}
	stripped := 0
	for _, status := range f.Statuses {
		if strings.TrimSpace(status) != "" {
			stripped++
		}
	}
	switch {
	case len(f.Sources) > 1 && stripped > 1:
		return f, badFilter("multiple sources cannot be combined with multiple statuses")
	case len(f.Statuses) > 20:
		return f, badFilter("statuses accepts at most 20 values")
	case len(f.Sources) > 20:
		return f, badFilter("sources accepts at most 20 values")
	}
	return f, nil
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

func queryBool(in apix.Input, name string, issues *[]apix.Issue) *bool {
	if len(in.Query(name)) == 0 {
		return nil
	}
	v, problems := apix.QueryBool(in, name)
	*issues = append(*issues, problems...)
	return &v
}

func queryDate(in apix.Input, name string, required bool) (*time.Time, *apix.Issue) {
	raw, exists := queryValue(in, name)
	if !exists {
		if required {
			return nil, &apix.Issue{Loc: []any{"query", name}, Type: "missing", Msg: "Field required"}
		}
		return nil, nil
	}
	if epoch, err := strconv.ParseInt(raw, 10, 64); err == nil {
		if epoch < -20000000000 || epoch > 20000000000 {
			return new(time.UnixMilli(epoch).UTC()), nil
		}
		return new(time.Unix(epoch, 0).UTC()), nil
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateTime, time.DateOnly} {
		if stamp, err := time.Parse(layout, raw); err == nil {
			if _, offset := stamp.Zone(); offset == 0 {
				stamp = stamp.UTC()
			}
			return &stamp, nil
		}
	}
	reason := "invalid character in year"
	if len(raw) < 10 {
		reason = "input is too short"
	} else if _, err := strconv.Atoi(raw[:4]); err == nil {
		reason = "unexpected extra characters at the end of the input"
	}
	return nil, &apix.Issue{Loc: []any{"query", name}, Type: "datetime_from_date_parsing", Msg: "Input should be a valid datetime or date, " + reason, Input: raw, Context: map[string]any{"error": reason}}
}

// naiveDate reports a date given without an offset, which Python parses as a naive datetime.
func naiveDate(in apix.Input, name string) bool {
	raw, exists := queryValue(in, name)
	if !exists {
		return false
	}
	if _, err := strconv.ParseInt(raw, 10, 64); err == nil {
		return false
	}
	return !strings.HasSuffix(raw, "Z") && !strings.ContainsAny(raw[min(10, len(raw)):], "+-")
}

func dates(in apix.Input, required bool, issues *[]apix.Issue) (*time.Time, *time.Time) {
	start, first := queryDate(in, "start_date", required)
	end, last := queryDate(in, "end_date", required)
	for _, issue := range []*apix.Issue{first, last} {
		if issue != nil {
			*issues = append(*issues, *issue)
		}
	}
	return start, end
}

func decodePredicates(in apix.Input, f *Filter, list bool) *apix.Error {
	var issues []apix.Issue
	if list {
		f.Limit = 100
		if raw, ok := queryValue(in, "limit"); ok {
			f.Limit, issues = apix.QueryInt(in, "limit")
			if len(issues) == 0 && f.Limit < 1 {
				issues = append(issues, apix.Issue{Type: "greater_than_equal", Loc: []any{"query", "limit"}, Msg: "Input should be greater than or equal to 1", Input: raw, Context: map[string]any{"ge": 1}})
			} else if f.Limit > 1000 {
				issues = append(issues, apix.Issue{Type: "less_than_equal", Loc: []any{"query", "limit"}, Msg: "Input should be less than or equal to 1000", Input: raw, Context: map[string]any{"le": 1000}})
			}
		}
		if raw, ok := queryValue(in, "offset"); ok {
			offset, problems := apix.QueryInt(in, "offset")
			f.Offset = offset
			issues = append(issues, problems...)
			if offset < 0 {
				issues = append(issues, apix.Issue{Type: "greater_than_equal", Loc: []any{"query", "offset"}, Msg: "Input should be greater than or equal to 0", Input: raw, Context: map[string]any{"ge": 0}})
			}
		}
	}
	discarded := queryBool(in, "include_discarded", &issues)
	f.IncludeDiscarded = discarded != nil && *discarded
	f.Start, f.End = dates(in, false, &issues)
	f.StartNaive, f.EndNaive = naiveDate(in, "start_date"), naiveDate(in, "end_date")
	f.Starred = queryBool(in, "starred", &issues)
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	return nil
}

func decodeFilter(list bool) func(apix.Input) (Filter, *apix.Error) {
	return func(in apix.Input) (Filter, *apix.Error) {
		f := Filter{Sources: queryList(in, "sources"), Statuses: queryList(in, "statuses")}
		if issue := decodePredicates(in, &f, list); issue != nil {
			return f, issue
		}
		if f.Start != nil {
			f.Start = new(f.Start.UTC())
		}
		if f.End != nil {
			f.End = new(f.End.UTC())
		}
		f.Folder, f.FolderSet = queryValue(in, "folder_id")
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
	var issues []apix.Issue
	start, end := dates(in, true, &issues)
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	start, end = new(start.UTC()), new(end.UTC())
	if start.After(*end) || end.Sub(*start) > 31*24*time.Hour {
		return q, badFilter("start_date and end_date must define a window of at most 31 days")
	}
	name, exists := queryValue(in, "tz")
	if !exists {
		name = "UTC"
	}
	// ZoneInfo propagates ENAMETOOLONG from the tzdata lookup.
	for component := range strings.SplitSeq(name, "/") {
		if len(component) > 255 && !strings.HasPrefix(name, "/") && !strings.Contains(name, "..") {
			return q, pythonServerError()
		}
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
	list.Headers = []string{homeModeHeader, listTranscriptHeader, platformHeader}
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/conversations", Policy: list, Handle: apix.Typed(decodeList,
			func(ctx context.Context, call apix.Call, f Filter) (ListPage, error) {
				f.Now = clk.Now()
				page, err := reader.ListPage(ctx, call, f)
				return page, responseError(err)
			}, listOutput)},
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

// listOutput is routers/conversations.py's list response: the encoded rows and
// list_page_headers.apply, plus the truncation header of a page cut by its read budget.
func listOutput(page ListPage) apix.Output {
	header := map[string]string{
		"Content-Type":                 "application/json",
		"X-Omi-Conversation-Page-Size": strconv.Itoa(page.PageSize),
		"X-Omi-Has-More":               strconv.FormatBool(page.HasMore),
	}
	if page.HasMore && page.NextCursor != "" {
		header["X-Omi-Next-Cursor"] = page.NextCursor
	}
	if page.Truncated {
		header["X-Omi-List-Truncated"] = "true"
	}
	if page.HomeMode != "" {
		header["X-Omi-Home-Page-Mode"] = page.HomeMode
	}
	return apix.Output{Raw: page.Body, Header: header}
}
