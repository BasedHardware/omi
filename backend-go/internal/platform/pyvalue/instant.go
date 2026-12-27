package pyvalue

import (
	"math"
	"strings"
	"time"
	"unicode/utf8"
)

// Instant is models/pre_pairing_quarantine.py utc_datetime: a stored time, an ISO 8601 string or positive epoch
// seconds, in UTC at Python's microsecond. Anything else is no time, which a caller reads as one it cannot vouch for.
func Instant(v any) (time.Time, bool) {
	switch x := v.(type) {
	case time.Time:
		return x.UTC().Truncate(time.Microsecond), true
	case string:
		return isoFormat(strings.TrimSpace(x))
	}
	epoch, ok := Number(v)
	if !ok || !(epoch > 0) || epoch >= 253402300800 { // year 10000
		return time.Time{}, false
	}
	whole, fraction := math.Modf(epoch)
	return time.Unix(int64(whole), int64(math.RoundToEven(fraction*1e6))*1000).UTC(), true
}

// Number is a Python int or float; a bool is neither here.
func Number(v any) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case float64:
		return x, true
	default:
		return 0, false
	}
}

// isoFormat is datetime.fromisoformat over the forms a stored time takes; naive reads as UTC. Python also reads the days
// of a week and fractions of an offset. Those are no time here, and hide what they were to bound.
func isoFormat(s string) (time.Time, bool) {
	s = strings.Replace(s, "Z", "+00:00", 1)
	for _, date := range []string{"2006-01-02", "20060102"} {
		day, clock := s, ""
		if len(s) > len(date) {
			_, width := utf8.DecodeRuneInString(s[len(date):])
			day, clock = s[:len(date)], s[len(date)+width:] // Any one character lies between them.
		}
		for _, layout := range clockLayouts(len(s) > len(date)) {
			t, err := time.Parse(date+"T"+layout, day+"T"+clock)
			if err != nil {
				continue
			}
			_, offset := t.Zone()
			return t.UTC().Truncate(time.Microsecond), -86400 < offset && offset < 86400
		}
	}
	return time.Time{}, false
}

// clockLayouts are the times of day Python reads: with or without colons, minutes, seconds and an offset, or none at all.
func clockLayouts(timed bool) []string {
	if !timed {
		return []string{""}
	}
	var out []string
	for _, clock := range []string{"15:04:05", "15:04", "15", "150405", "1504"} {
		for _, zone := range []string{"-07:00", "", "-0700", "-07", "-07:00:00"} {
			out = append(out, clock+zone)
		}
	}
	return out
}
