package chatsessionstore

import (
	"encoding/json"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// pyTime is a datetime as FastAPI writes it: UTC as "Z", another offset kept, naive bare.
type pyTime struct {
	t      time.Time
	offset *int // seconds east of UTC; nil for a naive value
}

func (p pyTime) MarshalJSON() ([]byte, error) {
	t := p.t
	if p.offset != nil {
		t = t.In(time.FixedZone("", *p.offset))
	}
	text := t.Format("2006-01-02T15:04:05")
	if us := t.Nanosecond() / 1000; us != 0 {
		text += "." + strconv.Itoa(1_000_000 + us)[1:]
	}
	switch {
	case p.offset == nil:
	case *p.offset == 0:
		text += "Z"
	default:
		text += t.Format("-07:00")
	}
	return json.Marshal(text)
}

var isoDatetime = regexp.MustCompile(`^(\d{4})-(\d{2})-(\d{2})(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?)?\s*(Z|z|[+-]\d{2}:?\d{2})?$`)

// pyDatetime is a lax Pydantic datetime: a stored timestamp, an ISO 8601 string, or Unix
// seconds (milliseconds past 2e10).
func pyDatetime(value any) (pyTime, bool) {
	utc := 0
	switch v := value.(type) {
	case time.Time:
		return pyTime{t: v.UTC().Truncate(time.Microsecond), offset: &utc}, true
	case int64:
		return unixTime(float64(v))
	case float64:
		return unixTime(v)
	case string:
		m := isoDatetime.FindStringSubmatch(v)
		if m == nil {
			return pyTime{}, false
		}
		n := func(s string) int {
			i, err := strconv.Atoi(s)
			if err != nil {
				return 0
			}
			return i
		}
		frac := 0
		if m[7] != "" {
			digits := (m[7] + "000000")[:6]
			frac = n(digits) * 1000
		}
		loc := time.UTC
		var offset *int
		if m[8] != "" {
			off := 0
			if z := strings.ToUpper(m[8]); z != "Z" {
				digits := strings.ReplaceAll(z[1:], ":", "")
				off = (n(digits[:2])*60 + n(digits[2:])) * 60
				if z[0] == '-' {
					off = -off
				}
			}
			offset, loc = &off, time.FixedZone("", off)
		}
		t := time.Date(n(m[1]), time.Month(n(m[2])), n(m[3]), n(m[4]), n(m[5]), n(m[6]), frac, loc)
		if year := n(m[1]); year < 1 || t.Year() != year || t.Month() != time.Month(n(m[2])) || t.Day() != n(m[3]) || t.Hour() != n(m[4]) || t.Minute() != n(m[5]) || t.Second() != n(m[6]) {
			return pyTime{}, false
		}
		return pyTime{t: t, offset: offset}, true
	}
	return pyTime{}, false
}

func unixTime(seconds float64) (pyTime, bool) {
	if math.IsNaN(seconds) || math.IsInf(seconds, 0) {
		return pyTime{}, false
	}
	if math.Abs(seconds) > 2e10 {
		seconds /= 1000
	}
	whole, frac := math.Modf(seconds)
	t := time.Unix(int64(whole), int64(math.Round(frac*1e6))*1000).UTC()
	utc := 0
	return pyTime{t: t, offset: &utc}, true
}
