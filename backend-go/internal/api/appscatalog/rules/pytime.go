package rules

import (
	"strings"
	"time"
)

// Stamp is a point in time as the Python wire carries it: an instant, and whether the
// stored value named a zone. A value without one is written back without one.
type Stamp struct {
	At    time.Time
	Naive bool
}

// ParseStamp reads a stored timestamp the way the Python models do: a Firestore timestamp,
// an ISO 8601 or str(datetime) string, or a number of seconds (milliseconds above 2e10)
// since the epoch.
func ParseStamp(v any) (Stamp, bool) {
	switch value := v.(type) {
	case time.Time:
		return Stamp{At: value}, true
	case string:
		return parseStampText(strings.TrimSpace(value))
	case float64:
		return stampFromNumber(value), true
	case int64:
		return stampFromNumber(float64(value)), true
	default:
		return Stamp{}, false
	}
}

func stampFromNumber(n float64) Stamp {
	const millisAbove = 2e10
	if n > millisAbove || n < -millisAbove {
		n /= 1000
	}
	whole := int64(n)
	return Stamp{At: time.Unix(whole, int64((n-float64(whole))*1e9)).UTC()}
}

func parseStampText(text string) (Stamp, bool) {
	text = strings.Replace(text, " ", "T", 1)
	for _, layout := range []string{"2006-01-02T15:04:05.999999999Z07:00", "2006-01-02T15:04:05.999999999Z0700", "2006-01-02T15:04Z07:00"} {
		if at, err := time.Parse(layout, text); err == nil {
			return Stamp{At: at}, true
		}
	}
	for _, layout := range []string{"2006-01-02T15:04:05.999999999", "2006-01-02T15:04", "2006-01-02"} {
		if at, err := time.Parse(layout, text); err == nil {
			return Stamp{At: at, Naive: true}, true
		}
	}
	return Stamp{}, false
}

// String writes the stamp as pydantic serialises a datetime: ISO 8601, microseconds only
// when non-zero, "Z" for UTC, a numeric offset otherwise, nothing for a naive value.
func (s Stamp) String() string {
	at := s.At
	out := at.Format("2006-01-02T15:04:05")
	if micros := at.Nanosecond() / 1000; micros != 0 {
		out += "." + leftPad(micros)
	}
	if s.Naive {
		return out
	}
	if _, offset := at.Zone(); offset == 0 {
		return out + "Z"
	}
	return out + at.Format("-07:00")
}

func leftPad(micros int) string {
	digits := []byte("000000")
	for i := len(digits) - 1; i >= 0 && micros > 0; i-- {
		digits[i] = byte('0' + micros%10)
		micros /= 10
	}
	return string(digits)
}
