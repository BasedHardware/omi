package stagedtasks

import (
	"encoding/json"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func literalIssue(d Document, loc []any, key, expected string) apix.Issue {
	return apix.Issue{Type: "literal_error", Loc: append(slices.Clone(loc), key), Input: d[key], Msg: "Input should be " + expected, Context: Document{"expected": expected}}
}

func proposalOrigin(raw any, loc []any) validation {
	d := nested(raw)
	if d == nil {
		return validation{modelIssue(loc, raw)}
	}
	var issues validation
	if v, ok := d["policy_revision"]; ok && v != "explicit-reminders-v1" {
		issues = append(issues, literalIssue(d, loc, "policy_revision", "'explicit-reminders-v1'"))
	}
	for _, key := range []string{"input_revision", "speaker_evidence_revision"} {
		issues = append(issues, requiredField(d, loc, key)...)
		issues = append(issues, candidateString(d, key, loc, 128, false)...)
	}
	if d["source_at"] != nil {
		issues = append(issues, proposalTime(d, loc, "source_at")...)
	}
	if _, ok := d["extracted_at"]; ok {
		issues = append(issues, proposalTime(d, loc, "extracted_at")...)
	} else {
		issues = append(issues, requiredField(d, loc, "extracted_at")...)
	}
	if v := d["review_reason"]; v != nil && v != "owner_unresolved" {
		issues = append(issues, literalIssue(d, loc, "review_reason", "'owner_unresolved'"))
	}
	return append(issues, proposalExtras(d, loc, "policy_revision", "input_revision", "speaker_evidence_revision", "source_at", "extracted_at", "review_reason")...)
}

func proposalTime(d Document, loc []any, key string) validation {
	raw := d[key]
	at, naive, problem := candidateTime(raw)
	issue := apix.Issue{Loc: append(slices.Clone(loc), key), Input: raw}
	switch raw.(type) {
	case string, json.Number:
	default:
		issue.Type = "datetime_type"
		issue.Msg = "Input should be a valid datetime"
		return validation{issue}
	}
	switch {
	case problem != "":
		issue.Type = "datetime_from_date_parsing"
		issue.Msg = "Input should be a valid datetime or date, " + problem
		issue.Context = Document{"error": problem}
	case at.Year() == 0:
		issue.Type = "datetime_parsing"
		issue.Msg = "Input should be a valid datetime, year 0 is out of range"
		issue.Context = Document{"error": "year 0 is out of range"}
	case naive:
		issue.Type = "timezone_aware"
		issue.Msg = "Input should have timezone info"
	default:
		d[key] = at.Format(time.RFC3339Nano)
		return nil
	}
	return validation{issue}
}

func proposalDue(raw any, loc []any) validation {
	d := nested(raw)
	if d == nil {
		return validation{modelIssue(loc, raw)}
	}
	issues := requiredField(d, loc, "kind")
	issues = append(issues, taskEnum(d, loc, "kind", "none", "date", "instant", "unresolved")...)
	if v := d["date"]; v != nil {
		const pattern = `^\d{4}-\d{2}-\d{2}$`
		if _, ok := v.(string); !ok {
			issues = append(issues, candidateString(d, "date", loc, 10, false)...)
		} else if !regexp.MustCompile(pattern).MatchString(text(v)) {
			issues = append(issues, apix.Issue{Type: "string_pattern_mismatch", Loc: append(slices.Clone(loc), "date"), Input: v, Msg: "String should match pattern '" + pattern + "'", Context: Document{"pattern": pattern}})
		}
	}
	if d["timezone"] != nil {
		issues = append(issues, candidateString(d, "timezone", loc, 1<<20, false)...)
	}
	if d["instant"] != nil {
		issues = append(issues, proposalTime(d, loc, "instant")...)
	}
	if d["expression"] != nil {
		issues = append(issues, candidateString(d, "expression", loc, 512, false)...)
	}
	issues = append(issues, taskEnum(d, loc, "year_basis", "spoken", "source_relative", "next_future_occurrence")...)
	if d["reason"] != nil {
		issues = append(issues, candidateString(d, "reason", loc, 128, false)...)
	}
	issues = append(issues, proposalExtras(d, loc, "kind", "date", "timezone", "instant", "expression", "year_basis", "reason")...)
	if len(issues) == 0 {
		if msg := duePrecision(d); msg != "" {
			return validation{proposalValueError(loc, raw, msg)}
		}
	}
	return issues
}

func duePrecision(d Document) string {
	date, zone := text(d["date"]), text(d["timezone"])
	switch d["kind"] {
	case "date":
		if date == "" || zone == "" || d["instant"] != nil {
			return "date due requires a local date and timezone, without an instant"
		}
		if strings.HasPrefix(date, "0000") {
			return "year 0 is out of range"
		}
		if date[5:7] < "01" || date[5:7] > "12" {
			return "month must be in 1..12"
		}
		if _, err := time.Parse(time.DateOnly, date); err != nil {
			return "day is out of range for month"
		}
	case "instant":
		if d["instant"] == nil || zone == "" || d["date"] != nil {
			return "instant due requires an instant and timezone"
		}
	default:
		if d["date"] != nil || d["instant"] != nil {
			return "none/unresolved due cannot carry a date or instant"
		}
		if d["kind"] == "unresolved" && text(d["reason"]) == "" {
			return "unresolved due requires a reason"
		}
	}
	return dueZone(zone)
}

func dueZone(zone string) string {
	if zone != "" {
		if _, err := time.LoadLocation(zone); err != nil || zone == "Local" || strings.Contains(zone, "//") {
			return "invalid IANA timezone"
		}
	}
	return ""
}

func reconcileDue(change Document, loc []any) validation {
	due := nested(change["due"])
	if due == nil || change["due_at"] == nil {
		return nil
	}
	if due["kind"] != "instant" {
		return validation{proposalValueError(loc, change, "date/none/unresolved due cannot carry due_at")}
	}
	a, _, _ := stageDue(change["due_at"])
	b, _, _ := stageDue(due["instant"])
	if !a.Equal(b) {
		return validation{proposalValueError(loc, change, "due_at must agree with due.instant")}
	}
	return nil
}

func candidateTime(raw any) (time.Time, bool, string) {
	v := text(raw)
	n := len(v)
	if n > 15 && (v[n-5] == '+' || v[n-5] == '-') && v[n-3] != ':' {
		v = v[:n-2] + ":" + v[n-2:]
		raw = v
	}
	at, naive, problem := stageDue(raw)
	if problem != "" && len(v) >= 10 && problem != "invalid character in year" {
		switch {
		case v[4] != '-':
			problem = "invalid date separator, expected `-`"
		case strings.Trim(v[5:7], "0123456789") != "":
			problem = "invalid character in month"
		case v[7] != '-':
			problem = "invalid date separator, expected `-`"
		case strings.Trim(v[8:10], "0123456789") != "":
			problem = "invalid character in day"
		}
	}
	if _, offset := at.Zone(); offset >= 86400 || offset <= -86400 {
		problem = "unexpected extra characters at the end of the input"
	}
	return at, naive, problem
}
