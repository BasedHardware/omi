package stagedtasks

import (
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strconv"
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
	case naive:
		issue.Type = "timezone_aware"
		issue.Msg = "Input should have timezone info"
	case problem != "" || at.Year() == 0:
		_, numeric := raw.(json.Number)
		if numeric || problem == "" {
			if problem == "" {
				problem = "year 0 is out of range"
			}
			issue.Type = "datetime_parsing"
			issue.Msg = "Input should be a valid datetime, " + problem
		} else {
			issue.Type = "datetime_from_date_parsing"
			issue.Msg = "Input should be a valid datetime or date, " + problem
		}
		issue.Context = Document{"error": problem}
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
	if number, ok := raw.(json.Number); ok {
		n, err := number.Float64()
		if err != nil && !math.IsInf(n, 0) {
			return time.Time{}, false, stageDateError(number.String())
		}
		// pydantic-core floors JSON numbers but uses the magnitude of
		// their original fractional part, including for negative values.
		return candidateEpoch(math.Floor(n), math.Abs(n-math.Trunc(n)))
	}
	v := text(raw)
	if n, fraction, ok := epochString(v); ok {
		return candidateEpoch(n, fraction)
	}
	if problem := candidateDateProblem(v); problem != "" {
		return time.Time{}, false, problem
	}
	if _, err := time.Parse(time.DateOnly, v[:10]); err != nil {
		return time.Time{}, false, stageDateError(v)
	}
	return candidateISO(v)
}

func candidateISO(v string) (time.Time, bool, string) {
	if len(v) > 10 {
		// speedate permits a space, underscore or either case of T and Z.
		v = v[:10] + strings.NewReplacer("t", "T", "_", "T", "z", "Z", "−", "-").Replace(v[10:])
	}
	n := len(v)
	if n > 15 && (v[n-5] == '+' || v[n-5] == '-') && v[n-3] != ':' {
		v = v[:n-2] + ":" + v[n-2:]
		n++
	}
	const extra = "unexpected extra characters at the end of the input"
	if n > 10 && (n < 16 || v[13] != ':') {
		return time.Time{}, false, extra
	}
	if n > 16 && (v[n-6] == '+' || v[n-6] == '-') && v[n-2:] == "60" {
		return time.Time{}, false, extra
	}
	at, naive, problem := stageDue(v)
	if _, offset := at.Zone(); offset >= 86400 || offset <= -86400 {
		problem = extra
	}
	return at, naive, problem
}

// speedate 0.15 parses a decimal string one digit at a time. Parsing
// the entire string as a float rounds some microseconds differently.
func epochString(value string) (float64, float64, bool) {
	unsigned := strings.TrimPrefix(value, "-")
	if unsigned == value {
		unsigned = strings.TrimPrefix(value, "+")
	}
	whole, part, decimal := strings.Cut(unsigned, ".")
	integer, err := strconv.ParseUint(whole, 10, 63)
	if err != nil {
		return 0, 0, false
	}
	n := float64(integer)
	place := 10.0
	for _, r := range part {
		if r < '0' || r > '9' {
			return 0, 0, false
		}
		n += float64(r-'0') / place
		place *= 10
	}
	if strings.HasPrefix(value, "-") {
		n = -n
	}
	// Decimal strings normalize before datetime construction. Integer
	// strings go directly to the usual seconds/milliseconds test.
	if decimal && math.Abs(n) > 2e10 {
		n /= 1000
	}
	return math.Floor(n), n - math.Floor(n), true
}

func candidateEpoch(seconds, fraction float64) (time.Time, bool, string) {
	micros := int64(math.Round(fraction * 1e6))
	if math.Abs(seconds) > 2e10 {
		micros += int64(math.Mod(seconds, 1000)) * 1000
		seconds = math.Trunc(seconds / 1000)
	}
	if seconds < -62167219200 {
		return time.Time{}, false, "dates before 0000 are not supported as unix timestamps"
	}
	if seconds >= 253402300800 {
		return time.Time{}, false, "dates after 9999 are not supported as unix timestamps"
	}
	at := time.Unix(int64(seconds), micros*1000).UTC()
	if at.Year() < 0 {
		return time.Time{}, false, "dates before 0000 are not supported as unix timestamps"
	}
	if at.Year() > 9999 {
		return time.Time{}, false, "dates after 9999 are not supported as unix timestamps"
	}
	return at, false, ""
}

func candidateDateProblem(v string) string {
	const digits = "0123456789"
	switch {
	case len(v) < 10:
		return "input is too short"
	case strings.Trim(v[:4], digits) != "":
		return "invalid character in year"
	case v[4] != '-':
		return "invalid date separator, expected `-`"
	case strings.Trim(v[5:7], digits) != "":
		return "invalid character in month"
	case v[7] != '-':
		return "invalid date separator, expected `-`"
	case strings.Trim(v[8:10], digits) != "":
		return "invalid character in day"
	}
	return ""
}
