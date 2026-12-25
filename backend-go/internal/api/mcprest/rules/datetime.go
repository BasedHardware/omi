// Package rules implements pure MCP REST wire and storage projections.
package rules

import (
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// DateTime retains whether a parsed datetime carried a timezone.
type DateTime struct {
	Time        time.Time
	Aware       bool
	offsetNanos int
}

// Instant is the exact point on the timeline for a store filter.
func (d DateTime) Instant() time.Time {
	return d.Time.Add(-time.Duration(d.offsetNanos))
}

// ISOFormat matches Python's datetime.isoformat, with a fixed six-digit microsecond field when needed.
func (d DateTime) ISOFormat() string {
	stamp := d.Time.Format("2006-01-02T15:04:05")
	if micros := d.Time.Nanosecond() / 1000; micros != 0 {
		stamp += "." + strconv.Itoa(micros + 1_000_000)[1:]
	}
	if !d.Aware {
		return stamp
	}
	_, offset := d.Time.Zone()
	sign := "+"
	if offset < 0 {
		sign, offset = "-", -offset
	}
	zone := fmt.Sprintf("%s%02d:%02d", sign, offset/3600, offset/60%60)
	if d.offsetNanos != 0 || offset%60 != 0 {
		zone += fmt.Sprintf(":%02d", offset%60)
	}
	if d.offsetNanos != 0 {
		zone += fmt.Sprintf(".%06d", max(d.offsetNanos, -d.offsetNanos)/1000)
	}
	return stamp + zone
}

func wireUTC(at time.Time) string {
	stamp := DateTime{Time: at.UTC()}
	return stamp.ISOFormat() + "Z"
}

// ParseISO accepts the calendar and week date forms of datetime.fromisoformat.
func ParseISO(input string) (DateTime, bool) {
	date, rest, ok := isoDate(input)
	if !ok || rest == "" {
		return DateTime{Time: date}, ok
	}
	_, n := utf8.DecodeRuneInString(rest)
	clock, offset, aware := splitZone(rest[n:])
	h, m, s, ns, ok := isoClock(clock, false)
	if !ok {
		return DateTime{}, false
	}
	zone := time.UTC
	offsetNanos := 0
	if aware {
		seconds, nanos, ok := isoOffset(offset, false)
		if !ok {
			return DateTime{}, false
		}
		zone = time.FixedZone("", seconds)
		offsetNanos = nanos
	}
	return DateTime{Time: time.Date(date.Year(), date.Month(), date.Day(), h, m, s, ns, zone), Aware: aware, offsetNanos: offsetNanos}, true
}

func isoDate(input string) (time.Time, string, bool) {
	if len(input) < 8 || input[:4] == "0000" {
		return time.Time{}, "", false
	}
	if input[4] == 'W' || strings.HasPrefix(input[4:], "-W") {
		return isoWeek(input)
	}
	layout := "20060102"
	if input[4] == '-' {
		layout = "2006-01-02"
	}
	if len(input) < len(layout) {
		return time.Time{}, "", false
	}
	d, err := time.Parse(layout, input[:len(layout)])
	return d, input[len(layout):], err == nil
}

func isoWeek(input string) (time.Time, string, bool) {
	year, ok := digits(input[:4])
	text := input[4:]
	extended := text[0] == '-'
	if extended {
		text = text[1:]
	}
	if !ok || len(text) < 3 {
		return time.Time{}, "", false
	}
	week, ok := digits(text[1:3])
	day, rest := 1, text[3:]
	if !ok {
		return time.Time{}, "", false
	}
	if extended && strings.HasPrefix(rest, "-") {
		if len(rest) < 2 {
			return time.Time{}, "", false
		}
		day, ok = digits(rest[1:2])
		rest = rest[2:]
	} else if !extended && len(rest) > 0 && rest[0] >= '0' && rest[0] <= '9' {
		day, _ = digits(rest[:1])
		rest = rest[1:]
	}
	if !ok || week < 1 || week > 53 || day < 1 || day > 7 {
		return time.Time{}, "", false
	}
	jan := time.Date(year, 1, 4, 0, 0, 0, 0, time.UTC)
	d := jan.AddDate(0, 0, 7*(week-1)+day-1-(int(jan.Weekday())+6)%7)
	isoYear, isoWeek := d.ISOWeek()
	return d, rest, isoYear == year && isoWeek == week && d.Year() >= 1 && d.Year() <= 9999
}

func splitZone(s string) (clock, offset string, aware bool) {
	i := strings.IndexAny(s, "+-Z")
	if i < 0 {
		return s, "", false
	}
	return s[:i], s[i:], true
}

func isoClock(s string, offset bool) (hour, minute, second, nano int, valid bool) {
	whole, frac := s, ""
	if i := strings.IndexAny(s, ".,"); i >= 0 {
		whole, frac = s[:i], s[i+1:]
		if frac == "" || strings.Trim(frac, "0123456789") != "" {
			return 0, 0, 0, 0, false
		}
		micros, _ := digits((frac + "000000")[:6])
		nano = micros * 1000
	}
	if strings.Contains(whole, ":") && len(whole) != 5 && len(whole) != 8 {
		return 0, 0, 0, 0, false
	}
	if len(whole) == 5 || len(whole) == 8 {
		if whole[2] != ':' || len(whole) == 8 && whole[5] != ':' {
			return 0, 0, 0, 0, false
		}
		if strings.Count(whole, ":") != (len(whole)-2)/3 {
			return 0, 0, 0, 0, false
		}
		whole = strings.ReplaceAll(whole, ":", "")
	}
	if len(whole) != 2 && len(whole) != 4 && len(whole) != 6 {
		return 0, 0, 0, 0, false
	}
	value, ok := digits(whole)
	switch len(whole) {
	case 2:
		hour = value
	case 4:
		hour, minute = value/100, value%100
	case 6:
		hour, minute, second = value/10000, value/100%100, value%100
	}
	return hour, minute, second, nano, ok && hour < 24 && (offset || minute < 60 && second < 60)
}

func digits(s string) (int, bool) {
	if s == "" || strings.Trim(s, "0123456789") != "" {
		return 0, false
	}
	n, err := strconv.Atoi(s)
	return n, err == nil
}

func isoOffset(s string, strict bool) (int, int, bool) {
	if s == "Z" {
		return 0, 0, true
	}
	h, m, ss, ns, ok := isoClock(s[1:], !strict)
	seconds := 3600*h + 60*m + ss
	if seconds == 0 {
		ns = 0 // datetime.fromisoformat treats a fractional zero offset as UTC.
	}
	if s[0] == '-' {
		seconds, ns = -seconds, -ns
	}
	return seconds, ns, ok && seconds > -86400 && seconds < 86400
}

// ParseDateTime accepts Pydantic datetime query and response values.
func ParseDateTime(s string) (DateTime, bool) {
	if d, ok := pydanticISO(s); ok {
		return d, true
	}
	if n, err := strconv.ParseFloat(s, 64); err == nil && strings.Trim(s, "0123456789+-.") == "" {
		return epochDateTime(n)
	}
	return DateTime{}, false
}

func pydanticISO(s string) (DateTime, bool) {
	if len(s) == 10 {
		d, err := time.Parse("2006-01-02", s)
		return DateTime{Time: d}, err == nil && d.Year() > 0
	}
	if len(s) < 16 || s[4] != '-' || s[7] != '-' || !strings.ContainsRune("Tt _", rune(s[10])) || s[13] != ':' {
		return DateTime{}, false
	}
	clock, zone, aware := splitZone(strings.ReplaceAll(s[11:], "−", "-"))
	if clean, found := strings.CutSuffix(clock, "z"); found {
		if aware {
			return DateTime{}, false
		}
		clock, zone, aware = clean, "Z", true
	}
	if len(clock) != 5 && (len(clock) < 8 || clock[5] != ':') {
		return DateTime{}, false
	}
	if aware {
		if zone != "Z" && (zone[0] == 'Z' || len(zone) != 5 && len(zone) != 6) {
			return DateTime{}, false
		}
		if _, _, ok := isoOffset(zone, true); !ok {
			return DateTime{}, false
		}
	}
	return ParseISO(s[:11] + clock + zone)
}

func epochDateTime(value float64) (DateTime, bool) {
	if math.Abs(value) > 20_000_000_000 {
		value /= 1000
	}
	if math.IsNaN(value) || value < -62_135_596_800 || value >= 253_402_300_800 {
		return DateTime{}, false
	}
	seconds, fraction := math.Modf(value)
	at := time.Unix(int64(seconds), int64(math.Round(fraction*1e6))*1000).UTC()
	return DateTime{Time: at, Aware: true}, true
}
