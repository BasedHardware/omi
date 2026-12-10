package rules

import (
	"strings"
	"time"
)

// ParseISO parses the forms of Python 3.11's datetime.fromisoformat that clients send: an
// extended (YYYY-MM-DD) or basic (YYYYMMDD) date, optionally followed by any one separator
// character and a time HH[:MM[:SS[.fraction]]] (or HHMM[SS]), optionally followed by Z or a
// numeric offset. Fractions beyond microseconds are truncated, as Python does. It reports
// whether the text carried an offset: a naive value is returned as UTC with aware false.
//
// ISO week dates (2026-W50-4) are the one fromisoformat form not accepted here; no client
// sends them, and DESIGN.md lists it with the decoder differences.
func ParseISO(text string) (at time.Time, aware bool, ok bool) {
	if strings.HasSuffix(text, "Z") {
		text = text[:len(text)-1] + "+00:00"
	}
	year, month, day, rest, ok := isoDate(text)
	if !ok {
		return time.Time{}, false, false
	}
	if rest == "" {
		return dateTime(year, month, day, clockTime{}, 0)
	}
	// Any single character separates date and time. It may be multi-byte.
	_, size := firstRune(rest)
	clockText, offsetText := splitOffset(rest[size:])
	clock, ok := isoClock(clockText)
	if !ok {
		return time.Time{}, false, false
	}
	if offsetText == "" {
		return dateTime(year, month, day, clock, 0)
	}
	offset, ok := isoOffset(offsetText)
	if !ok {
		return time.Time{}, false, false
	}
	at, _, ok = dateTime(year, month, day, clock, offset)
	return at, true, ok
}

type clockTime struct{ hour, minute, second, micro int }

func dateTime(year, month, day int, clock clockTime, offset time.Duration) (time.Time, bool, bool) {
	local := time.Date(year, time.Month(month), day, clock.hour, clock.minute, clock.second, clock.micro*1000, time.UTC)
	// time.Date normalises an impossible date (February 30); Python refuses it.
	if local.Year() != year || int(local.Month()) != month || local.Day() != day {
		return time.Time{}, false, false
	}
	if offset == 0 {
		return local, false, true
	}
	// The instant keeps the offset it was written with, as a Python datetime does, so a
	// response can render it the way Python would.
	return local.Add(-offset).In(time.FixedZone("", int(offset/time.Second))), false, true
}

func firstRune(text string) (rune, int) {
	for _, r := range text {
		return r, len(string(r))
	}
	return 0, 0
}

func isoDate(text string) (year, month, day int, rest string, ok bool) {
	if len(text) >= 10 && text[4] == '-' && text[7] == '-' {
		year, okY := digits(text[0:4])
		month, okM := digits(text[5:7])
		day, okD := digits(text[8:10])
		return year, month, day, text[10:], okY && okM && okD && validDate(year, month, day)
	}
	if len(text) >= 8 {
		year, okY := digits(text[0:4])
		month, okM := digits(text[4:6])
		day, okD := digits(text[6:8])
		return year, month, day, text[8:], okY && okM && okD && validDate(year, month, day)
	}
	return 0, 0, 0, "", false
}

func validDate(year, month, day int) bool {
	return year >= 1 && month >= 1 && month <= 12 && day >= 1 && day <= 31
}

// splitOffset cuts a time string at the sign that starts its UTC offset.
func splitOffset(text string) (clock, offset string) {
	if index := strings.IndexAny(text, "+-"); index >= 0 {
		return text[:index], text[index:]
	}
	return text, ""
}

func isoClock(text string) (clockTime, bool) {
	var out clockTime
	body, fraction, hasFraction := cutAny(text, ".,")
	parts, ok := clockFields(body)
	if !ok || len(parts) == 0 || len(parts) > 3 {
		return out, false
	}
	// A fraction is only valid after the seconds field.
	if hasFraction && len(parts) != 3 {
		return out, false
	}
	fields := [3]int{}
	for index, part := range parts {
		value, ok := digits(part)
		if !ok || len(part) != 2 {
			return out, false
		}
		fields[index] = value
	}
	out.hour, out.minute, out.second = fields[0], fields[1], fields[2]
	if out.hour > 23 || out.minute > 59 || out.second > 59 {
		return out, false
	}
	if hasFraction {
		micro, ok := microseconds(fraction)
		if !ok {
			return out, false
		}
		out.micro = micro
	}
	return out, true
}

// clockFields splits HH:MM:SS (extended) or HHMMSS (basic) into two-digit fields.
func clockFields(body string) ([]string, bool) {
	if strings.Contains(body, ":") {
		return strings.Split(body, ":"), true
	}
	if len(body)%2 != 0 {
		return nil, false
	}
	var parts []string
	for index := 0; index < len(body); index += 2 {
		parts = append(parts, body[index:index+2])
	}
	return parts, true
}

func cutAny(text, separators string) (before, after string, found bool) {
	if index := strings.IndexAny(text, separators); index >= 0 {
		return text[:index], text[index+1:], true
	}
	return text, "", false
}

func microseconds(fraction string) (int, bool) {
	if fraction == "" {
		return 0, false
	}
	if _, ok := digits(fraction); !ok {
		return 0, false
	}
	if len(fraction) > 6 {
		fraction = fraction[:6]
	}
	for len(fraction) < 6 {
		fraction += "0"
	}
	return digits(fraction)
}

func isoOffset(text string) (time.Duration, bool) {
	sign := time.Duration(1)
	if text[0] == '-' {
		sign = -1
	}
	clock, ok := isoClock(text[1:])
	if !ok {
		return 0, false
	}
	offset := time.Duration(clock.hour)*time.Hour + time.Duration(clock.minute)*time.Minute +
		time.Duration(clock.second)*time.Second + time.Duration(clock.micro)*time.Microsecond
	return sign * offset, true
}

// digits parses a non-empty run of ASCII digits (at most nine, which covers every field).
func digits(text string) (int, bool) {
	if text == "" || len(text) > 9 {
		return 0, false
	}
	value := 0
	for index := 0; index < len(text); index++ {
		c := text[index]
		if c < '0' || c > '9' {
			return 0, false
		}
		value = value*10 + int(c-'0')
	}
	return value, true
}
