package rules

import (
	"strings"
	"time"
)

// ISOTime is Python's datetime.isoformat() for a UTC time: microseconds only when they are
// not zero, and the offset written +00:00. It is how created_at and verified_at are stored.
func ISOTime(t time.Time) string {
	utc := t.UTC().Truncate(time.Microsecond)
	if utc.Nanosecond() == 0 {
		return utc.Format("2006-01-02T15:04:05") + "+00:00"
	}
	return utc.Format("2006-01-02T15:04:05.000000") + "+00:00"
}

// ParseISOTime reads a stored ISO-8601 time: a date and time separated by T or a space, an
// optional fraction, and an optional offset. A value with no offset is UTC. Anything else
// is not a time, and a claim dated by it is treated as expired.
func ParseISOTime(value string) (time.Time, bool) {
	text := strings.Replace(value, " ", "T", 1)
	for _, layout := range []string{"2006-01-02T15:04:05.999999999Z07:00", "2006-01-02T15:04:05.999999999"} {
		if parsed, err := time.Parse(layout, text); err == nil {
			return parsed.UTC(), true
		}
	}
	return time.Time{}, false
}

// TokenTTL is the lifetime of a call token.
const TokenTTL = time.Hour
