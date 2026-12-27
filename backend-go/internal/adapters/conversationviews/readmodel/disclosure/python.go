package disclosure

import (
	"math"
	"strings"
	"time"
	"unicode/utf8"
)

// instant is pre_pairing_quarantine.utc_datetime: a stored time, an ISO 8601 string or positive
// epoch seconds, in UTC at Python's microsecond. Anything else is None, which every caller here
// reads as time it cannot vouch for.
func instant(v any) (time.Time, bool) {
	switch x := v.(type) {
	case time.Time:
		return x.UTC().Truncate(time.Microsecond), true
	case string:
		return isoFormat(strings.TrimSpace(x))
	}
	epoch, ok := number(v)
	if !ok || !(epoch > 0) || epoch >= 253402300800 { // year 10000
		return time.Time{}, false
	}
	whole, fraction := math.Modf(epoch)
	return time.Unix(int64(whole), int64(math.RoundToEven(fraction*1e6))*1000).UTC(), true
}

// isoFormat is datetime.fromisoformat over the forms a stored time takes; naive reads as UTC.
func isoFormat(s string) (time.Time, bool) {
	s = strings.Replace(s, "Z", "+00:00", 1)
	for _, date := range []string{"2006-01-02", "20060102"} {
		day, clock := s, ""
		if len(s) > len(date) {
			_, width := utf8.DecodeRuneInString(s[len(date):])
			day, clock = s[:len(date)], s[len(date)+width:] // Any one character lies between them.
		}
		for _, layout := range clockLayouts(len(s) > len(date)) {
			if t, err := time.Parse(date+"T"+layout, day+"T"+clock); err == nil {
				return t.UTC().Truncate(time.Microsecond), true
			}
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

// number is a Python int or float; a bool is neither here.
func number(v any) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case float64:
		return x, true
	default:
		return 0, false
	}
}

// field is dict.get(name, missing): a stored null is not missing.
func field(fields map[string]any, name string, missing any) any {
	if v, ok := fields[name]; ok {
		return v
	}
	return missing
}

// as is v when Python's isinstance(v, T) holds, else T's zero value.
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}

// validID is media_disclosure._valid_id.
func validID(v any) (string, bool) {
	id, ok := v.(string)
	return id, ok && id != "" && !strings.Contains(id, "/")
}

// truthy is Python's bool() over the values docstore decodes.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	case []byte:
		return len(x) > 0
	default:
		n, isNumber := number(v)
		return !isNumber || n != 0
	}
}
