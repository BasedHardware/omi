package pyvalue

import (
	"strings"
	"time"
)

// DateTime formats a stored timestamp or ISO string for a Pydantic datetime
// field. Naive values stay naive. UTC uses Z and fractions have six digits.
func DateTime(raw any) string {
	t, naive, ok := parseTime(raw)
	if !ok {
		return ""
	}
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	if !naive {
		layout += "Z07:00"
	}
	return t.Format(layout)
}

// Timestamp treats a missing offset as UTC for comparisons.
func Timestamp(value any) (time.Time, bool) {
	if text, ok := value.(string); ok {
		value = strings.TrimSpace(text)
	}
	t, _, ok := parseTime(value)
	return t, ok
}

// AwareTimestamp accepts only timezone-aware values, as required for MemoryItem.
func AwareTimestamp(value any) (time.Time, bool) {
	t, naive, ok := parseTime(value)
	return t, ok && !naive
}

func parseTime(value any) (time.Time, bool, bool) {
	switch v := value.(type) {
	case time.Time:
		return v, false, !v.IsZero()
	case string:
		if len(v) > 10 {
			v = v[:10] + strings.ToUpper(v[10:])
			if v[10] == ' ' {
				v = v[:10] + "T" + v[11:]
			}
		}
		for _, clock := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04"} {
			for _, zone := range []string{"Z07:00", "-0700", ""} {
				if t, err := time.Parse(clock+zone, v); err == nil {
					return t, zone == "", true
				}
			}
		}
		if t, err := time.Parse(time.DateOnly, v); err == nil {
			return t, true, true
		}
	}
	return time.Time{}, false, false
}
