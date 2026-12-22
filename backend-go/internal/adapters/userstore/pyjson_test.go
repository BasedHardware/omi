package userstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
)

// The want strings are Python's json.dumps(..., default=str) output for the same values.
func TestGeolocationJSONMatchesPython(t *testing.T) {
	f := func(v float64) *float64 { return &v }
	s := func(v string) *string { return &v }
	at := time.Date(2026, 1, 2, 3, 0, 0, 120000000, time.FixedZone("", -(5*3600+30*60)))
	full := users.Geolocation{
		GooglePlaceID: s(`p<&>"\`), Latitude: f(48.8566), Longitude: f(2), Address: s("Zürich 😀\n"),
		LocationType: s("city"), CapturedAt: &at, CaptureSource: s("manual"), Accuracy: f(1e-05), Altitude: f(1e16),
	}
	utc := time.Date(2026, 1, 2, 3, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		in   users.Geolocation
		want string
	}{
		{full, `{"google_place_id": "p<&>\"\\", "latitude": 48.8566, "longitude": 2.0, "address": "Z\u00fcrich \ud83d\ude00\n", ` +
			`"location_type": "city", "captured_at": "2026-01-02 03:00:00.120000-05:30", "capture_source": "manual", ` +
			`"accuracy": 1e-05, "altitude": 1e+16}`},
		{users.Geolocation{Latitude: f(52.52001), Longitude: f(13.40495), CapturedAt: &utc, Altitude: f(35)},
			`{"latitude": 52.52001, "longitude": 13.40495, "captured_at": "2026-01-02 03:00:00+00:00", "altitude": 35.0}`},
	} {
		if got := geolocationJSON(tc.in); got != tc.want {
			t.Errorf("got  %s\nwant %s", got, tc.want)
		}
	}
}
