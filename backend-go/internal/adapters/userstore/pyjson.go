package userstore

import (
	"bytes"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// geolocationJSON is the bytes Python's cache_user_geolocation writes:
// json.dumps(Geolocation.model_dump() without None, default=str). Pusher and the Python API
// read this key, so the bytes match: model field order, ", " and ": " separators, ASCII-only
// strings, float repr ("35.0") and str(datetime) ("2026-01-02 03:00:00+00:00").
func geolocationJSON(g users.Geolocation) string {
	var b bytes.Buffer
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
			pyvalue.WriteString(&b, *v)
		}
	}
	num := func(key string, v *float64) {
		if v != nil {
			field(key)
			b.WriteString(pyvalue.Float(*v))
		}
	}
	str("google_place_id", g.GooglePlaceID)
	num("latitude", g.Latitude)
	num("longitude", g.Longitude)
	str("address", g.Address)
	str("location_type", g.LocationType)
	if g.CapturedAt != nil {
		field("captured_at")
		pyvalue.WriteString(&b, pyDatetime(*g.CapturedAt))
	}
	str("capture_source", g.CaptureSource)
	num("accuracy", g.Accuracy)
	num("altitude", g.Altitude)
	b.WriteByte('}')
	return b.String()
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
