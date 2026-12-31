package compat

import (
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var cursorPattern = regexp.MustCompile("^[A-Za-z0-9_-]+$")
var unixTime = regexp.MustCompile("^[+-]?[0-9]+([.][0-9]+)?$")

func listIssues(in apix.Input) []apix.Issue {
	var issues []apix.Issue
	for _, key := range []string{"from", "to"} {
		raw, missing := apix.QueryString(in, key)
		if missing != nil {
			issues = append(issues, missing...)
			continue
		}
		if reason := dateError(raw); reason != "" {
			issues = append(issues, apix.Issue{Type: "datetime_from_date_parsing", Loc: []any{"query", key}, Input: raw, Msg: "Input should be a valid datetime or date, " + reason, Context: object{"error": reason}})
		}
	}
	if raw, missing := apix.QueryString(in, "limit"); missing == nil {
		n, bad := apix.QueryInt(in, "limit")
		switch {
		case bad != nil:
			issues = append(issues, bad...)
		case n < 1:
			issues = append(issues, apix.Issue{Type: "greater_than_equal", Loc: []any{"query", "limit"}, Input: raw, Msg: "Input should be greater than or equal to 1", Context: object{"ge": 1}})
		case n > 100:
			issues = append(issues, apix.Issue{Type: "less_than_equal", Loc: []any{"query", "limit"}, Input: raw, Msg: "Input should be less than or equal to 100", Context: object{"le": 100}})
		}
	}
	if raw, missing := apix.QueryString(in, "cursor"); missing == nil {
		switch {
		case utf8.RuneCountInString(raw) > 200:
			issues = append(issues, tooLong([]any{"query", "cursor"}, raw, 200))
		case !cursorPattern.MatchString(raw):
			issues = append(issues, apix.Issue{Type: "string_pattern_mismatch", Loc: []any{"query", "cursor"}, Input: raw, Msg: "String should match pattern '" + cursorPattern.String() + "'", Context: object{"pattern": cursorPattern.String()}})
		}
	}
	return issues
}

func dateError(raw string) string {
	if validDate(raw) && !strings.HasPrefix(raw, "0000-") {
		return ""
	}
	if unixTime.MatchString(raw) {
		n, err := strconv.ParseFloat(raw, 64)
		if n > 2e10 || n < -2e10 {
			n /= 1000
		}
		if err == nil && n >= -62135596800 && n < 253402300800 {
			return ""
		}
	}
	return dateReason(raw)
}

func dateReason(raw string) string {
	if len(raw) < 10 {
		return "input is too short"
	}
	for i, ch := range []byte(raw[:10]) {
		if i == 4 || i == 7 {
			if ch != '-' {
				return "invalid date separator, expected `-`"
			}
		} else if ch < '0' || ch > '9' {
			return "invalid character in " + []string{"year", "year", "year", "year", "", "month", "month", "", "day", "day"}[i]
		}
	}
	if raw[5:7] < "01" || raw[5:7] > "12" {
		return "month value is outside expected range of 1-12"
	}
	if !validDate(raw[:10]) {
		return "day value is outside expected range"
	}
	return "unexpected extra characters at the end of the input"
}

func validDate(raw string) bool {
	if len(raw) == 10 {
		_, err := time.Parse(time.DateOnly, raw)
		return err == nil
	}
	if len(raw) < 11 {
		return false
	}
	raw = raw[:10] + strings.ReplaceAll(strings.ToUpper(raw[10:]), " ", "T")
	for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04"} {
		for _, zone := range []string{"Z07:00", "-0700", ""} {
			if _, err := time.Parse(layout+zone, raw); err == nil {
				return true
			}
		}
	}
	return false
}
