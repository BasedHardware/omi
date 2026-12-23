package syncfinalization

import (
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
)

var (
	reminderPrefix = regexp.MustCompile(`^(?:on|at|by)\s+`)
	reminderISO    = regexp.MustCompile(`^\d{4}-\d\d-\d\d[t ]\d\d:\d\d(?::\d\d)?(z|[+-]\d\d:\d\d)?$`)
	reminderDate   = regexp.MustCompile(`^\d{4}-\d\d-\d\d$`)
	reminderMonth  = regexp.MustCompile(`^([a-z]+)\s+(?:the\s+)?(.+?)(?:,?\s+(\d{4}))?$`)
	reminderSuffix = regexp.MustCompile(`(\d)(?:st|nd|rd|th)$`)
)

// Mirror reminder_policy.resolve_due. Date-only speech never acquires an hour.
func resolveReminderDue(expression string, source time.Time, zoneName string) map[string]any {
	due := map[string]any{"kind": "none", "date": nil, "instant": nil, "timezone": nil, "expression": nil, "year_basis": nil, "reason": nil}
	if expression == "" {
		return due
	}
	due["expression"], due["kind"] = expression, "unresolved"
	zone, err := time.LoadLocation(zoneName)
	if err != nil || zoneName == "" || zoneName == "Local" {
		due["reason"] = "missing_capture_timezone"
		return due
	}
	text := strings.Trim(reminderPrefix.ReplaceAllString(strings.ToLower(strings.TrimSpace(expression)), ""), " .")
	if m := reminderISO.FindStringSubmatch(text); m != nil {
		dt, reason := reminderInstant(text, m[1], zone)
		if reason != "" {
			due["reason"] = reason
			return due
		}
		due["kind"], due["instant"], due["timezone"], due["year_basis"] = "instant", dt.UTC(), zoneName, "spoken"
		return due
	}
	local := source.In(zone)
	today := time.Date(local.Year(), local.Month(), local.Day(), 0, 0, 0, 0, time.UTC)
	date, basis, reason := reminderDay(text, today)
	if reason != "" {
		due["reason"] = reason
		return due
	}
	due["kind"], due["date"], due["timezone"], due["year_basis"] = "date", date.Format(time.DateOnly), zoneName, basis
	return due
}

func reminderInstant(text, offset string, zone *time.Location) (time.Time, string) {
	text = strings.ToUpper(strings.Replace(text, " ", "T", 1))
	wall := parseDue(strings.TrimSuffix(text, strings.ToUpper(offset)), time.UTC)
	if wall.Year() < 1 || wall.IsZero() {
		return time.Time{}, "invalid_date_or_time"
	}
	if offset != "" {
		dt := parseDue(text, zone)
		_, want := dt.Zone()
		if dt.IsZero() || want <= -86400 || want >= 86400 {
			return time.Time{}, "invalid_date_or_time"
		}
		if _, actual := dt.In(zone).Zone(); actual != want {
			return time.Time{}, "offset_timezone_conflict"
		}
		return dt, ""
	}
	// Round trip each candidate offset. Zero or two matches requires review.
	var found time.Time
	for _, dt := range []time.Time{wall.Add(-24 * time.Hour), wall.Add(24 * time.Hour)} {
		_, candidate := dt.In(zone).Zone()
		instant := wall.Add(-time.Duration(candidate) * time.Second)
		if _, actual := instant.In(zone).Zone(); actual != candidate {
			continue
		}
		if !found.IsZero() && !found.Equal(instant) {
			return time.Time{}, "dst_gap_or_fold"
		}
		found = instant
	}
	if found.IsZero() {
		return found, "dst_gap_or_fold"
	}
	return found, ""
}

func reminderDay(text string, today time.Time) (time.Time, string, string) {
	if reminderDate.MatchString(text) {
		dt, err := time.Parse(time.DateOnly, text)
		if err != nil || dt.Year() < 1 {
			return time.Time{}, "", "invalid_date"
		}
		return dt, "spoken", ""
	}
	if text == "today" || text == "tomorrow" {
		if text == "tomorrow" {
			today = today.AddDate(0, 0, 1)
		}
		return today, "source_relative", ""
	}
	return reminderMonthDay(text, today)
}

func reminderMonthDay(text string, today time.Time) (time.Time, string, string) {
	match := reminderMonth.FindStringSubmatch(strings.ReplaceAll(text, "-", " "))
	if match == nil {
		return time.Time{}, "", "unsupported_or_ambiguous_expression"
	}
	month, err := time.Parse("January", match[1])
	if err != nil {
		return time.Time{}, "", "unsupported_or_ambiguous_expression"
	}
	token := reminderSuffix.ReplaceAllString(match[2], "$1")
	day, err := strconv.Atoi(token)
	if err != nil {
		ordinalDays := strings.Split("first,second,third,fourth,fifth,sixth,seventh,eighth,ninth,tenth,eleventh,twelfth,thirteenth,fourteenth,fifteenth,sixteenth,seventeenth,eighteenth,nineteenth,twentieth,twenty first,twenty second,twenty third,twenty fourth,twenty fifth,twenty sixth,twenty seventh,twenty eighth,twenty ninth,thirtieth,thirty first", ",")
		day = slices.Index(ordinalDays, token) + 1
	}
	if day < 1 || day > 31 {
		return time.Time{}, "", "invalid_date"
	}
	year, last, basis := today.Year(), today.Year()+8, "next_future_occurrence"
	if match[3] != "" {
		year, err = strconv.Atoi(match[3])
		if err != nil {
			return time.Time{}, "", "invalid_date"
		}
		last, basis = year, "spoken"
	}
	for ; year <= last && year >= 1 && year <= 9999; year++ {
		d := time.Date(year, month.Month(), day, 0, 0, 0, 0, time.UTC)
		if d.Day() == day && (basis == "spoken" || !d.Before(today)) {
			return d, basis, ""
		}
	}
	return time.Time{}, "", "invalid_date"
}
