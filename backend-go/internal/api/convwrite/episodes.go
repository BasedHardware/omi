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

type episodeRequest struct {
	channel, build string
	issues         []apix.Issue
}

func episode(r Reader, pattern string) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (episodeRequest, *apix.Error) {
		req := episodeRequest{channel: strings.ToLower(strings.TrimSpace(in.Header(channel))), build: strings.TrimSpace(in.Header("X-App-Build"))}
		if req.channel != "beta" && req.channel != "store" {
			req.channel = "unknown"
		}
		if pattern == "/v1/episodes" {
			req.issues = listIssues(in)
		}
		return req, nil
	}, func(ctx context.Context, c apix.Call, req episodeRequest) (map[string]any, error) {
		// FastAPI runs the beta marker dependency even when a query is invalid.
		if err := r.Episode(ctx, c, pattern, req.channel, req.build); err != nil {
			return nil, err
		}
		if len(req.issues) > 0 {
			return nil, apix.Invalid(req.issues...)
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
			issues = append(issues, apix.Issue{Loc: []any{"query", key}, Input: raw, Type: "datetime_from_date_parsing", Msg: "Input should be a valid datetime or date, " + why, Context: map[string]any{"error": why}})
		}
	}
	if values := in.Query("limit"); len(values) > 0 {
		n, bad := apix.QueryInt(in, "limit")
		raw := values[len(values)-1]
		switch {
		case bad != nil:
			issues = append(issues, bad...)
		case n < 1:
			issues = append(issues, apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "greater_than_equal", Msg: "Input should be greater than or equal to 1", Context: map[string]any{"ge": 1}})
		case n > 100:
			issues = append(issues, apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "less_than_equal", Msg: "Input should be less than or equal to 100", Context: map[string]any{"le": 100}})
		}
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

func dateError(raw string) string {
	if v, err := strconv.ParseFloat(raw, 64); err == nil && v >= -62135596800000 && v < 253402300800000 {
		return ""
	}
	if len(raw) < 10 {
		return "input is too short"
	}
	if _, err := time.Parse(time.DateOnly, raw[:10]); err != nil {
		if _, e := strconv.Atoi(raw[:4]); e != nil {
			return "invalid character in year"
		}
		if raw[4] != '-' {
			return "invalid date separator, expected `-`"
		}
		if m, e := strconv.Atoi(raw[5:7]); e != nil {
			return "invalid character in month"
		} else if m == 0 || m > 12 {
			return "month value is outside expected range of 1-12"
		}
		return "day value is outside expected range"
	}
	if len(raw) == 10 {
		return ""
	}
	canonical := strings.ToUpper(strings.Replace(raw, " ", "T", 1))
	for _, layout := range []string{time.RFC3339, "2006-01-02T15:04:05", "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z07:00", "2006-01-02T15:04Z0700", "2006-01-02T15:04"} {
		if _, err := time.Parse(layout, canonical); err == nil {
			return ""
		}
	}
	return "unexpected extra characters at the end of the input"
}
