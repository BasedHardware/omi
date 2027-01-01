package rules

import (
	"strconv"
	"time"
)

// PyISOTime formats t as Python's datetime.isoformat() does for a UTC value: microsecond
// precision, the fraction omitted when it is zero, and the given offset suffix ("+00:00"
// as FastAPI serialises a stored timestamp, "Z" as the proactivity models do).
func PyISOTime(t time.Time, suffix string) string {
	utc := t.UTC()
	out := utc.Format("2006-01-02T15:04:05")
	if micro := utc.Nanosecond() / 1000; micro != 0 {
		digits := strconv.Itoa(micro)
		out += "." + "000000"[len(digits):] + digits
	}
	return out + suffix
}
