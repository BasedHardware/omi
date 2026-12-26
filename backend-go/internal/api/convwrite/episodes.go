package convwrite

import (
	"context"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const episodeDetail = "/v1/episodes/{episode_id}"

func episode(pattern string) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (struct{}, *apix.Error) {
		var issues []apix.Issue
		if pattern == "/v1/episodes" {
			issues = listIssues(in)
		} else if strings.HasSuffix(pattern, "/wrap-up") || strings.HasSuffix(pattern, "/assign-speaker") {
			issues = episodeBody(in.Body, strings.HasSuffix(pattern, "/wrap-up"))
		}
		if len(issues) > 0 {
			return struct{}{}, apix.Invalid(issues...)
		}
		return struct{}{}, nil
	}, func(context.Context, apix.Call, struct{}) (map[string]any, error) {
		if strings.HasPrefix(pattern, episodeDetail) {
			return nil, &apix.Error{Status: 404, Reason: "episodes_unavailable", Detail: "Episodes are not available"}
		}
		if pattern != "/v1/episodes" {
			return map[string]any{"enabled": false, "episode": nil}, nil
		}
		return map[string]any{"enabled": false, "episodes": []any{}, "next_cursor": nil}, nil
	}, func(body map[string]any) apix.Output { return apix.Output{Body: body} })
}

func listIssues(in apix.Input) []apix.Issue {
	var issues []apix.Issue
	for _, key := range []string{"from", "to"} {
		raw, missing := apix.QueryString(in, key)
		if missing != nil {
			issues = append(issues, missing...)
			continue
		}
		if why := dateError(raw); why != "" {
			kind, prefix := "datetime_from_date_parsing", "Input should be a valid datetime or date, "
			if why == yearZero {
				kind, prefix = "datetime_parsing", "Input should be a valid datetime, "
			}
			issues = append(issues, apix.Issue{Loc: []any{"query", key}, Input: raw, Type: kind, Msg: prefix + why, Context: map[string]any{"error": why}})
		}
	}
	if values := in.Query("limit"); len(values) > 0 {
		_, bad := pageLimit(in)
		issues = append(issues, bad...)
	}
	if cursors := in.Query("cursor"); len(cursors) > 0 {
		issues = append(issues, cursorIssues(cursors[len(cursors)-1])...)
	}
	return issues
}

func cursorIssues(raw string) []apix.Issue {
	const pattern = "^[A-Za-z0-9_-]+$"
	if utf8.RuneCountInString(raw) > 200 {
		return []apix.Issue{{Loc: []any{"query", "cursor"}, Input: raw, Type: "string_too_long", Msg: "String should have at most 200 characters", Context: map[string]any{"max_length": 200}}}
	}
	ok, err := regexp.MatchString(pattern, raw)
	if err != nil || !ok {
		return []apix.Issue{{Loc: []any{"query", "cursor"}, Input: raw, Type: "string_pattern_mismatch", Msg: "String should match pattern '" + pattern + "'", Context: map[string]any{"pattern": pattern}}}
	}
	return nil
}

const yearZero = "year 0 is out of range"

var unixDate = regexp.MustCompile(`^[+-]?[0-9]+(\.[0-9]*)?$`)
var episodeTime = regexp.MustCompile(`^[Tt ]([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9]([.,][0-9]+)?)?([Zz]|[+-]([01][0-9]|2[0-3]):?[0-5][0-9])?$`)

func dateError(raw string) string {
	if v, err := strconv.ParseFloat(raw, 64); err == nil && unixDate.MatchString(raw) {
		switch {
		case v < -62167219200000:
			return "dates before 0000 are not supported as unix timestamps"
		case v < -62135596800000:
			return yearZero
		case v >= 253402300800000:
			return "dates after 9999 are not supported as unix timestamps"
		}
		return ""
	}
	if len(raw) < 10 {
		return "input is too short"
	}
	if _, err := time.Parse(time.DateOnly, raw[:10]); err != nil {
		if _, e := strconv.Atoi(raw[:4]); e != nil {
			return "invalid character in year"
		}
		if raw[4] != '-' || raw[7] != '-' {
			return "invalid date separator, expected `-`"
		}
		if m, e := strconv.Atoi(raw[5:7]); e != nil {
			return "invalid character in month"
		} else if m == 0 || m > 12 {
			return "month value is outside expected range of 1-12"
		}
		if _, e := strconv.Atoi(raw[8:10]); e != nil {
			return "invalid character in day"
		}
		return "day value is outside expected range"
	}
	if len(raw) > 10 && !episodeTime.MatchString(raw[10:]) {
		return "unexpected extra characters at the end of the input"
	}
	if raw[:4] == "0000" {
		return yearZero
	}
	return ""
}

func pageLimit(in apix.Input) (int, []apix.Issue) {
	var issues []apix.Issue
	n, bad := apix.QueryInt(in, "limit")
	raw, _ := apix.QueryString(in, "limit")
	switch {
	case bad != nil:
		issues = append(issues, bad...)
	case n < 1:
		issues = append(issues, apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "greater_than_equal", Msg: "Input should be greater than or equal to 1", Context: map[string]any{"ge": 1}})
	case n > 100:
		issues = append(issues, apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "less_than_equal", Msg: "Input should be less than or equal to 100", Context: map[string]any{"le": 100}})
	}
	return n, issues
}
