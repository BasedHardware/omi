package conversations

import (
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var (
	calendarDate   = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}([Tt _][0-9]{2}:[0-9]{2}(:[0-9]{2}([.][0-9]+)?)?([Zz]|[+-][0-9]{2}:?[0-9]{2})?)?$`)
	decimalSeconds = regexp.MustCompile(`^[0-9]{1,10}[.][0-9]{1,6}$`)
	shortWord      = regexp.MustCompile(`^[A-Za-z]{1,9}$`)
	slashDate      = regexp.MustCompile(`^[0-9]{4}/[0-9]{2}/[0-9]{2}$`)
	invalidMonth   = regexp.MustCompile(`^[0-9]{4}-[0-9][A-Za-z]-[0-9]{2}`)
)

func listDate(raw string) (stamp time.Time, naive bool, reason string) {
	if epoch, err := strconv.ParseInt(raw, 10, 64); err == nil {
		if epoch < -20000000000 || epoch > 20000000000 {
			stamp = time.UnixMilli(epoch).UTC()
		} else {
			stamp = time.Unix(epoch, 0).UTC()
		}
		if stamp.Year() > 9999 {
			return time.Time{}, false, "dates after 9999 are not supported as unix timestamps"
		}
		if stamp.Year() < 1 {
			return time.Time{}, false, ReasonQueryInvalid
		}
		return stamp, false, ""
	}
	if decimalSeconds.MatchString(raw) {
		whole, part, _ := strings.Cut(raw, ".")
		sec, secErr := strconv.ParseInt(whole, 10, 64)
		micros, microErr := strconv.ParseInt((part + "000000")[:6], 10, 64)
		if secErr != nil || microErr != nil {
			return time.Time{}, false, ReasonQueryInvalid
		}
		return time.Unix(sec, micros*1000).UTC(), false, ""
	}
	return parseCalendar(raw)
}

func parseCalendar(raw string) (time.Time, bool, string) {
	switch {
	case shortWord.MatchString(raw):
		return time.Time{}, false, "input is too short"
	case slashDate.MatchString(raw):
		return time.Time{}, false, "invalid date separator, expected `-`"
	case invalidMonth.MatchString(raw):
		return time.Time{}, false, "invalid character in month"
	case !calendarDate.MatchString(raw):
		return time.Time{}, false, ReasonQueryInvalid
	}
	if raw[:4] == "0000" {
		return time.Time{}, false, "year 0 is out of range"
	}
	if raw[5:7] < "01" || raw[5:7] > "12" {
		return time.Time{}, false, "month value is outside expected range of 1-12"
	}
	date, err := time.Parse(time.DateOnly, raw[:10])
	if err != nil {
		return time.Time{}, false, "day value is outside expected range"
	}
	if len(raw) == 10 {
		return date, true, ""
	}
	return parseListTime(raw)
}

func parseListTime(raw string) (time.Time, bool, string) {
	text := raw[:10] + "T" + strings.ToUpper(raw[11:])
	naive := !strings.ContainsAny(text[11:], "Z+-")
	if naive {
		text += "Z"
	}
	if text[len(text)-5] == '+' || text[len(text)-5] == '-' {
		text = text[:len(text)-2] + ":" + text[len(text)-2:]
	}
	if text[16] != ':' {
		text = text[:16] + ":00" + text[16:]
	}
	if zone := text[len(text)-6:]; (zone[0] == '+' || zone[0] == '-') && (zone[1:3] > "23" || zone[4:] > "59") {
		return time.Time{}, false, ReasonQueryInvalid
	}
	stamp, err := time.Parse(time.RFC3339Nano, text)
	if err != nil {
		return time.Time{}, false, ReasonQueryInvalid
	}
	if _, offset := stamp.Zone(); offset == 0 {
		stamp = stamp.UTC()
	}
	return stamp.Truncate(time.Microsecond), naive, ""
}

func listDateField(in apix.Input, name string, f *Filter, issues *[]apix.Issue) (*time.Time, bool) {
	raw, ok := queryValue(in, name)
	if !ok {
		return nil, false
	}
	stamp, naive, reason := listDate(raw)
	if reason == "" {
		return &stamp, naive
	}
	if reason == ReasonQueryInvalid {
		f.Unsupported = reason
		return nil, false
	}
	kind, msg := "datetime_from_date_parsing", "Input should be a valid datetime or date, "
	if reason == "year 0 is out of range" {
		kind, msg = "datetime_parsing", "Input should be a valid datetime, "
	}
	*issues = append(*issues, apix.Issue{Loc: []any{"query", name}, Type: kind, Msg: msg + reason, Input: raw, Context: map[string]any{"error": reason}})
	return nil, false
}
