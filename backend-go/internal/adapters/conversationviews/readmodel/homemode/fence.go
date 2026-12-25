package homemode

import (
	"slices"
	"strings"
	"time"
)

// writerFence is home_visibility_index.writer_fence: Python 3.11's
// datetime.fromisoformat(raw.replace('Z', '+00:00')) on the stripped value, kept only when it
// carries an offset. The date follows CPython 3.11's Lib/datetime.py
// (_find_isoformat_datetime_separator, _parse_isoformat_date, _isoweek_to_gregorian) with the
// C module's strict digits; the time follows the C module (Modules/_datetimemodule.c), which
// is what the interpreter runs and is looser than the pure-Python one.
// testdata/oracle_config.json checks it against the backend's interpreter.
func writerFence(raw string) (time.Time, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return time.Time{}, false
	}
	return fromISO([]rune(strings.ReplaceAll(raw, "Z", "+00:00")))
}

func fromISO(s []rune) (time.Time, bool) {
	if len(s) < 7 {
		return time.Time{}, false
	}
	sep, ok := isoSeparator(s)
	if !ok {
		return time.Time{}, false
	}
	year, month, day, ok := isoDate(span(s, 0, sep))
	if !ok {
		return time.Time{}, false
	}
	clock, offset, aware, ok := isoTime(span(s, sep+1, len(s)))
	if !ok || !aware || !validDate(year, month, day) || clock[0] > 23 || clock[1] > 59 || clock[2] > 59 {
		return time.Time{}, false
	}
	local := time.Date(year, time.Month(month), day, clock[0], clock[1], clock[2], clock[3]*1000, time.UTC)
	return local.Add(-offset), true
}

// span is Python's s[from:to]: clamped, never out of range.
func span(s []rune, from, to int) []rune {
	from, to = min(max(from, 0), len(s)), min(max(to, 0), len(s))
	if from > to {
		return nil
	}
	return s[from:to]
}

func isoSeparator(s []rune) (int, bool) {
	n := len(s)
	if n == 7 {
		return 7, true
	}
	switch {
	case s[4] == '-' && s[5] == 'W':
		if n > 8 && s[8] == '-' {
			if n == 9 {
				return 0, false
			}
			if n > 10 && isDigitRune(s[10]) {
				return 8, true
			}
			return 10, true
		}
		return 8, true
	case s[4] == '-':
		return 10, true
	case s[4] == 'W':
		idx := 7
		for idx < n && isDigitRune(s[idx]) {
			idx++
		}
		if idx < 9 {
			return idx, true
		}
		if idx%2 == 0 {
			return 7, true
		}
		return 8, true
	default:
		return 8, true
	}
}

func isoDate(d []rune) (year, month, day int, ok bool) {
	if len(d) < 5 {
		return 0, 0, 0, false
	}
	year, ok = digits(span(d, 0, 4), 4)
	if !ok {
		return 0, 0, 0, false
	}
	hasSep := d[4] == '-'
	pos := 4 + b2i(hasSep)
	if string(span(d, pos, pos+1)) == "W" {
		week, valid := digits(span(d, pos+1, pos+3), 2)
		if !valid {
			return 0, 0, 0, false
		}
		pos += 3
		weekday := 1
		if len(d) > pos {
			if (d[pos] == '-') != hasSep {
				return 0, 0, 0, false
			}
			pos += b2i(hasSep)
			if weekday, ok = digits(span(d, pos, pos+1), 1); !ok {
				return 0, 0, 0, false
			}
		}
		return isoWeekDate(year, week, weekday)
	}
	if month, ok = digits(span(d, pos, pos+2), 2); !ok {
		return 0, 0, 0, false
	}
	pos += 2
	if (string(span(d, pos, pos+1)) == "-") != hasSep {
		return 0, 0, 0, false
	}
	pos += b2i(hasSep)
	day, ok = digits(span(d, pos, pos+2), 2)
	return year, month, day, ok
}

// isoTime is the C module's parse_isoformat_time: the offset starts at the first '+' or '-';
// an empty time is midnight, naive. Text the time part leaves unread is an error only when no
// offset follows, as in CPython.
func isoTime(t []rune) (clock [4]int, offset time.Duration, aware, ok bool) {
	if len(t) == 0 {
		return clock, 0, false, true
	}
	tz := slices.IndexFunc(t, func(c rune) bool { return c == '+' || c == '-' })
	end := len(t)
	if tz >= 0 {
		end = tz
	}
	clock, trailing, ok := hhmmssff(t, 0, end)
	if !ok || (tz < 0 && trailing) {
		return clock, 0, false, false
	}
	if tz < 0 {
		return clock, 0, false, true
	}
	parts, trailing, ok := hhmmssff(t, tz+1, len(t))
	if !ok || trailing {
		return clock, 0, false, false
	}
	offset = time.Duration(parts[0])*time.Hour + time.Duration(parts[1])*time.Minute +
		time.Duration(parts[2])*time.Second + time.Duration(parts[3])*time.Microsecond
	if t[tz] == '-' {
		offset = -offset
	}
	// datetime.timezone requires -24 h < offset < 24 h.
	if offset <= -24*time.Hour || offset >= 24*time.Hour {
		return clock, 0, false, false
	}
	return clock, offset, true, true
}

// hhmmssff is the C module's parse_hh_mm_ss_ff over t[p:end], reading t as the C string it
// is (a NUL past the end): HH[:?MM[:?SS[{.,:}f*]]]. trailing is its "not at the end" result.
func hhmmssff(t []rune, p, end int) (comps [4]int, trailing, ok bool) {
	at := func(i int) rune {
		if i < len(t) {
			return t[i]
		}
		return 0
	}
	hasSep := true
fields:
	for i := range 3 {
		v, valid := digits(span(t, p, p+2), 2)
		if !valid {
			return comps, false, false
		}
		comps[i] = v
		c := at(p + 2)
		p += 3
		if i == 0 {
			hasSep = c == ':'
		}
		switch {
		case p >= end:
			return comps, c != 0, true
		case hasSep && c == ':':
			continue // the next field; after seconds, a fraction
		case c == '.' || c == ',':
			break fields
		case !hasSep:
			p--
		default:
			return comps, false, false
		}
	}
	take := min(end-p, 6)
	v, ok := digits(span(t, p, p+take), take)
	if !ok {
		return comps, false, false
	}
	for range 6 - take { // _FRACTION_CORRECTION
		v *= 10
	}
	comps[3] = v
	p += take
	for isDigitRune(at(p)) { // digits past the sixth are truncated
		p++
	}
	return comps, at(p) != 0, true
}

// isoWeekDate is _isoweek_to_gregorian, then the datetime constructor's year bound.
func isoWeekDate(year, week, weekday int) (y, m, d int, ok bool) {
	if year < 1 || year > 9999 || weekday < 1 || weekday > 7 {
		return 0, 0, 0, false
	}
	jan1 := time.Date(year, 1, 1, 0, 0, 0, 0, time.UTC)
	if week < 1 || week > 53 || (week == 53 && jan1.Weekday() != time.Thursday &&
		(jan1.Weekday() != time.Wednesday || !leap(year))) {
		return 0, 0, 0, false
	}
	firstWeekday := (int(jan1.Weekday()) + 6) % 7 // Monday is 0
	monday := jan1.AddDate(0, 0, -firstWeekday)
	if firstWeekday > 3 {
		monday = monday.AddDate(0, 0, 7)
	}
	at := monday.AddDate(0, 0, (week-1)*7+weekday-1)
	if at.Year() > 9999 {
		return 0, 0, 0, false
	}
	return at.Year(), int(at.Month()), at.Day(), true
}

func validDate(year, month, day int) bool {
	if year < 1 || year > 9999 || month < 1 || month > 12 || day < 1 {
		return false
	}
	return day <= time.Date(year, time.Month(month)+1, 0, 0, 0, 0, 0, time.UTC).Day()
}

func leap(year int) bool { return year%4 == 0 && (year%100 != 0 || year%400 == 0) }

// digits reads exactly n ASCII digits, as the C module's parse_digits does.
func digits(r []rune, n int) (int, bool) {
	if len(r) != n {
		return 0, false
	}
	v := 0
	for _, c := range r {
		if !isDigitRune(c) {
			return 0, false
		}
		v = v*10 + int(c-'0')
	}
	return v, true
}

func isDigitRune(c rune) bool { return '0' <= c && c <= '9' }

func b2i(b bool) int {
	if b {
		return 1
	}
	return 0
}
