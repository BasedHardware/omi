package integrationsstore

import (
	"errors"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func queryValue(in apix.Input, name string) *string {
	vals := in.Query(name)
	if len(vals) == 0 {
		return nil
	}
	return &vals[len(vals)-1]
}

func issue(location, field, kind, message string, input any) apix.Issue {
	return apix.Issue{Type: kind, Loc: []any{location, field}, Msg: message, Input: input}
}

func queryInt(in apix.Input, name string, fallback, lower, upper int) (int, []apix.Issue) {
	raw := queryValue(in, name)
	if raw == nil {
		return fallback, nil
	}
	n, issues := apix.QueryInt(in, name)
	if len(issues) != 0 {
		return 0, issues
	}
	if n < lower {
		e := issue("query", name, "greater_than_equal", "Input should be greater than or equal to "+strconv.Itoa(lower), *raw)
		e.Context = map[string]any{"ge": lower}
		return 0, []apix.Issue{e}
	}
	if n > upper {
		e := issue("query", name, "less_than_equal", "Input should be less than or equal to "+strconv.Itoa(upper), *raw)
		e.Context = map[string]any{"le": upper}
		return 0, []apix.Issue{e}
	}
	return n, nil
}

func storedBool(raw any) (bool, bool) { return pyvalue.ParseBool(raw) }

func decodePosts(in apix.Input) (xPostsQuery, *apix.Error) {
	limit, issues := queryInt(in, "limit", 100, 1, 500)
	if len(issues) != 0 {
		switch issues[0].Type {
		case "greater_than_equal":
			issues[0].Context = map[string]any{"ge": 1}
		case "less_than_equal":
			issues[0].Context = map[string]any{"le": 500}
		}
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
