package pyvalue

import (
	"math"
	"time"
)

// Epoch follows Pydantic's datetime conversion. It applies the millisecond
// threshold to floor(value) and adds the absolute fractional seconds separately.
func Epoch(value float64) (time.Time, bool) {
	if math.IsNaN(value) || value < -62135596800000 || value >= 253402300800000 {
		return time.Time{}, false
	}
	whole := math.Floor(value)
	micros := int64(math.Round(math.Abs(value-math.Trunc(value)) * 1e6))
	seconds := int64(whole)
	if math.Abs(whole) > 2e10 {
		micros += seconds % 1000 * 1000
		seconds /= 1000
	}
	stamp := time.Unix(seconds, micros*1000).UTC()
	return stamp, stamp.Year() >= 1 && stamp.Year() <= 9999
}

// ParseStoredTime parses the ISO forms used in stored recaps and advice.
// A naive value is represented in UTC while retaining the absence of a zone.
func ParseStoredTime(text string) (stamp time.Time, naive, ok bool) {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", time.DateTime, time.DateOnly} {
		if stamp, err := time.Parse(layout, text); err == nil {
			return stamp, layout != time.RFC3339Nano, true
		}
	}
	return time.Time{}, false, false
}

// DateTime formats a Pydantic datetime with microsecond precision and its original offset.
func DateTime(stamp time.Time, naive bool) string {
	layout := "2006-01-02T15:04:05"
	if stamp.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	if !naive {
		layout += "Z07:00"
	}
	return stamp.Format(layout)
}
