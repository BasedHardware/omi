package rules

import (
	"strconv"
	"time"
)

// Pointer is a channel pointer: which immutable manifest a platform's channel serves.
type Pointer struct {
	Platform    Platform
	Channel     Channel
	ReleaseID   string
	Version     string
	BuildNumber int64
	Generation  int64
	UpdatedAt   time.Time
}

// Generation reads a stored generation or build: a non-negative integer, or its decimal
// text. A missing generation is 0.
func Generation(value any) (int64, bool) {
	if value == nil {
		return 0, true
	}
	if n, ok := asInt(value); ok {
		return n, n >= 0
	}
	text, ok := value.(string)
	if !ok || text == "" || asciiDigits(text) != len(text) {
		return 0, false
	}
	n, err := strconv.ParseInt(text, 10, 64)
	return n, err == nil
}

// PyISOFormat renders an instant as Python's datetime.isoformat() does for a UTC value:
// microseconds, omitted when zero, and "+00:00".
func PyISOFormat(t time.Time) string {
	t = t.UTC()
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	return t.Format(layout) + "+00:00"
}

// RFC3339Z renders an instant as PyISOFormat with "Z" in place of the offset.
func RFC3339Z(t time.Time) string {
	text := PyISOFormat(t)
	return text[:len(text)-len("+00:00")] + "Z"
}
