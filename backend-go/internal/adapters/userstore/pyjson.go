package userstore

import (
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
)

// geolocationJSON is the bytes Python's cache_user_geolocation writes:
// json.dumps(Geolocation.model_dump() without None, default=str). Pusher and the Python API
// read this key, so the bytes match: model field order, ", " and ": " separators, ASCII-only
// strings, float repr ("35.0") and str(datetime) ("2026-01-02 03:00:00+00:00").
func geolocationJSON(g users.Geolocation) string {
	var b strings.Builder
	b.WriteByte('{')
	field := func(key string) {
		if b.Len() > 1 {
			b.WriteString(", ")
		}
		b.WriteString(`"` + key + `": `)
	}
	str := func(key string, v *string) {
		if v != nil {
			field(key)
			writePyString(&b, *v)
		}
	}
	num := func(key string, v *float64) {
		if v != nil {
			field(key)
			b.WriteString(pyFloat(*v))
		}
	}
	str("google_place_id", g.GooglePlaceID)
	num("latitude", g.Latitude)
	num("longitude", g.Longitude)
	str("address", g.Address)
	str("location_type", g.LocationType)
	if g.CapturedAt != nil {
		field("captured_at")
		writePyString(&b, pyDatetime(*g.CapturedAt))
	}
	str("capture_source", g.CaptureSource)
	num("accuracy", g.Accuracy)
	num("altitude", g.Altitude)
	b.WriteByte('}')
	return b.String()
}

// pyFloat is repr(float) for a finite value: shortest round-trip digits, fixed notation
// with a trailing ".0" when the exponent is in [-4, 16), scientific otherwise.
func pyFloat(v float64) string {
	format := byte('f')
	if abs := max(v, -v); abs != 0 && (abs < 1e-4 || abs >= 1e16) {
		format = 'e'
	}
	s := strconv.FormatFloat(v, format, -1, 64)
	if format == 'f' && !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}

// pyDatetime is str() of the aware datetime pydantic parses: isoformat(" "), microseconds
// only when non-zero, and a "+HH:MM" offset ("+00:00" for Z).
func pyDatetime(t time.Time) string {
	out := t.Format("2006-01-02 15:04:05")
	if us := t.Nanosecond() / 1000; us != 0 {
		out += fmt.Sprintf(".%06d", us)
	}
	_, offset := t.Zone()
	sign := '+'
	if offset < 0 {
		sign, offset = '-', -offset
	}
	out += fmt.Sprintf("%c%02d:%02d", sign, offset/3600, offset/60%60)
	if offset%60 != 0 {
		out += fmt.Sprintf(":%02d", offset%60)
	}
	return out
}

// writePyString is json.dumps for one str with ensure_ascii=True.
func writePyString(b *strings.Builder, value string) {
	b.WriteByte('"')
	for _, r := range value {
		switch r {
		case '"', '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		default:
			switch {
			case r >= 0x20 && r < 0x7f:
				b.WriteRune(r)
			case r <= 0xffff:
				fmt.Fprintf(b, `\u%04x`, r)
			default:
				r -= 0x10000
				fmt.Fprintf(b, `\u%04x\u%04x`, 0xd800+(r>>10), 0xdc00+(r&0x3ff))
			}
		}
	}
	b.WriteByte('"')
}
