package integrationsstore

import (
	"errors"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func queryValue(in apix.Input, name string) *string {
	vals := in.Query(name)
	if len(vals) == 0 {
		return nil
	}
	return &vals[len(vals)-1]
}

func value(in apix.Input, name string) string {
	if v := queryValue(in, name); v != nil {
		return *v
	}
	return ""
}

func requireOwner(in apix.Input) (string, *apix.Error) {
	uid := queryValue(in, "uid")
	if uid == nil {
		return "", apix.Invalid(issue("query", "uid", "missing", "Field required", nil))
	}
	if !integrations.DocumentID(*uid) {
		return "", responseError(http.StatusBadRequest, apix.ReasonInvalidRequest, "Invalid uid")
	}
	return *uid, nil
}

func issue(location, field, kind, message string, input any) apix.Issue {
	return apix.Issue{Type: kind, Loc: []any{location, field}, Msg: message, Input: input}
}

func parseInt(value string) (int, bool) {
	raw := strings.TrimSpace(value)
	whole, fraction, hasFraction := strings.Cut(raw, ".")
	if hasFraction && (fraction == "" || strings.Trim(fraction, "0") != "") {
		return 0, false
	}
	n, err := strconv.Atoi(whole)
	return n, err == nil
}

func queryInt(in apix.Input, name string, fallback, lower, upper int) (int, []apix.Issue) {
	raw := queryValue(in, name)
	if raw == nil {
		return fallback, nil
	}
	n, valid := parseInt(*raw)
	switch {
	case !valid:
		return 0, []apix.Issue{issue("query", name, "int_parsing", "Input should be a valid integer, unable to parse string as an integer", *raw)}
	case n < lower:
		problem := issue("query", name, "greater_than_equal", "Input should be greater than or equal to "+strconv.Itoa(lower), *raw)
		problem.Context = map[string]any{"ge": lower}
		return 0, []apix.Issue{problem}
	case n > upper:
		problem := issue("query", name, "less_than_equal", "Input should be less than or equal to "+strconv.Itoa(upper), *raw)
		problem.Context = map[string]any{"le": upper}
		return 0, []apix.Issue{problem}
	default:
		return n, nil
	}
}

func storedBool(raw any) (bool, bool) {
	if v, ok := raw.(bool); ok {
		return v, true
	}
	switch n := raw.(type) {
	case int64:
		return n == 1, n == 0 || n == 1
	case float64:
		return n == 1, n == 0 || n == 1
	case string:
		switch strings.ToLower(n) {
		case "1", "true", "t", "yes", "y", "on":
			return true, true
		case "0", "false", "f", "no", "n", "off":
			return false, true
		}
	}
	return false, false
}

func queryBool(in apix.Input, key string) (*bool, []apix.Issue) {
	raw := queryValue(in, key)
	if raw == nil {
		return nil, nil
	}
	checked, valid := storedBool(*raw)
	if !valid {
		return nil, []apix.Issue{issue("query", key, "bool_parsing", "Input should be a valid boolean, unable to interpret input", *raw)}
	}
	return &checked, nil
}

func decodePosts(in apix.Input) (xPostsQuery, *apix.Error) {
	limit, issues := queryInt(in, "limit", 100, 1, 500)
	if len(issues) != 0 {
		return xPostsQuery{}, apix.Invalid(issues...)
	}
	kind := queryValue(in, "kind")
	if kind != nil && *kind != "tweet" && *kind != "bookmark" && *kind != "like" {
		return xPostsQuery{}, responseError(http.StatusBadRequest, apix.ReasonInvalidRequest, "kind must be one of: tweet, bookmark, like")
	}
	return xPostsQuery{limit: limit, kind: kind}, nil
}

func decodeJobs(in apix.Input) (int, *apix.Error) {
	n, issues := queryInt(in, "limit", 50, math.MinInt, math.MaxInt)
	if len(issues) != 0 {
		return 0, apix.Invalid(issues...)
	}
	return min(1000, max(1, n)), nil
}

func decodeMeetings(in apix.Input) (meetingsQuery, *apix.Error) {
	limit, limitIssues := queryInt(in, "limit", 50, 1, 100)
	start, startIssues := meetingDate(in, "start_date")
	end, endIssues := meetingDate(in, "end_date")
	issues := append(append(startIssues, endIssues...), limitIssues...)
	if len(issues) != 0 {
		return meetingsQuery{}, apix.Invalid(issues...)
	}
	return meetingsQuery{Start: start, End: end, limit: limit}, nil
}

func meetingDate(in apix.Input, key string) (*time.Time, []apix.Issue) {
	raw := queryValue(in, key)
	if raw == nil {
		return nil, nil
	}
	stamp, _, err := parseDate(*raw)
	if err != nil {
		if n, e := strconv.ParseFloat(*raw, 64); e == nil {
			if epoch, e := parseEpoch(n); e == nil {
				return &epoch, nil
			}
		}
		reason := "invalid character in year"
		if len(*raw) < 10 {
			reason = "input is too short"
		} else if _, e := strconv.Atoi((*raw)[:4]); e == nil {
			reason = "unexpected extra characters at the end of the input"
		}
		failure := issue("query", key, "datetime_from_date_parsing", "Input should be a valid datetime or date, "+reason, *raw)
		failure.Context = map[string]any{"error": reason}
		return nil, []apix.Issue{failure}
	}
	return new(stamp.UTC()), nil
}

func parseDate(raw string) (time.Time, bool, error) {
	if date, err := time.Parse(time.DateOnly, raw); err == nil {
		return date, true, nil
	}
	// ISO datetime permits a space in the separator and offsets without a colon.
	if len(raw) > 10 {
		raw = raw[:10] + strings.Replace(raw[10:], " ", "T", 1)
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z07:00", "2006-01-02T15:04Z0700"} {
			if date, err := time.Parse(layout, raw); err == nil {
				return date, false, nil
			}
		}
		for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04"} {
			if date, err := time.Parse(layout, raw); err == nil {
				return date, true, nil
			}
		}
	}
	return time.Time{}, false, errors.New("invalid ISO date")
}

func parseEpoch(value float64) (time.Time, error) {
	if math.Abs(value) > 2e10 {
		value /= 1000
	}
	if math.IsNaN(value) || value < -62135596800 || value >= 253402300800 {
		return time.Time{}, errors.New("invalid Unix timestamp")
	}
	seconds, fraction := math.Modf(value)
	return time.Unix(int64(seconds), int64(fraction*1e9)).UTC(), nil
}

func dateWindow(start, end, startName, endName string) (integrations.Window, *apix.Error) {
	from, e := appDate(start, startName, false)
	if e != nil {
		return integrations.Window{}, e
	}
	to, e := appDate(end, endName, true)
	return integrations.Window{Start: from, End: to}, e
}

func appDate(raw, name string, end bool) (*time.Time, *apix.Error) {
	if raw == "" {
		return nil, nil
	}
	date, _, err := parseDate(raw)
	if err != nil {
		return nil, responseError(http.StatusBadRequest, apix.ReasonInvalidRequest,
			"Invalid "+name+" format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD")
	}
	if len(raw) == len(time.DateOnly) && end {
		date = date.Add(24*time.Hour - time.Microsecond)
	}
	return &date, nil
}

func pageQuery(in apix.Input) (integrations.Page, []apix.Issue) {
	limit, limIssues := queryInt(in, "limit", 100, 1, 1000)
	offset, offIssues := queryInt(in, "offset", 0, 0, math.MaxInt)
	return integrations.Page{Limit: limit, Offset: offset}, append(limIssues, offIssues...)
}

func decodeMemories(in apix.Input) (appRequest[integrations.Page], *apix.Error) {
	p, issues := pageQuery(in)
	return appInput(in, p, issues)
}

func decodeConversations(in apix.Input) (appRequest[conversationRequest], *apix.Error) {
	p, issues := pageQuery(in)
	discarded, discardedIssues := queryBool(in, "include_discarded")
	maxSeg, segIssues := queryInt(in, "max_transcript_segments", 100, -1, 1000)
	q := conversationRequest{Page: p,
		IncludeDiscarded: discarded != nil && *discarded, Statuses: in.Query("statuses"),
		start: value(in, "start_date"), end: value(in, "end_date"), maxSegments: maxSeg}
	return appInput(in, q, append(append(issues, discardedIssues...), segIssues...))
}

func decodeTasks(in apix.Input) (appRequest[taskRequest], *apix.Error) {
	p, issues := pageQuery(in)
	completed, completionIssues := queryBool(in, "completed")
	q := taskRequest{Page: p, Completed: completed,
		ConversationID: queryValue(in, "conversation_id"), start: value(in, "start_date"), end: value(in, "end_date"),
		dueStart: value(in, "due_start_date"), dueEnd: value(in, "due_end_date")}
	return appInput(in, q, append(issues, completionIssues...))
}

func appInput[T any](in apix.Input, q T, issues []apix.Issue) (appRequest[T], *apix.Error) {
	if len(issues) != 0 {
		return appRequest[T]{}, apix.Invalid(issues...)
	}
	return appRequest[T]{appID: in.Path("app_id"), query: q}, nil
}
