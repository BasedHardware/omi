package entitlementstore

import (
	"testing"
	"time"
)

func TestCalendarBoundaries(t *testing.T) {
	for _, tc := range []struct {
		zone string
		wall time.Time
		utc  time.Time
	}{
		{"America/New_York", time.Date(2026, 3, 8, 0, 0, 0, 0, time.UTC), time.Date(2026, 3, 8, 5, 0, 0, 0, time.UTC)},
		{"America/New_York", time.Date(2026, 3, 9, 0, 0, 0, 0, time.UTC), time.Date(2026, 3, 9, 4, 0, 0, 0, time.UTC)},
		{"America/Sao_Paulo", time.Date(2018, 11, 4, 0, 0, 0, 0, time.UTC), time.Date(2018, 11, 4, 3, 0, 0, 0, time.UTC)},
		{"America/Havana", time.Date(2020, 11, 1, 0, 0, 0, 0, time.UTC), time.Date(2020, 11, 1, 4, 0, 0, 0, time.UTC)},
	} {
		location, err := time.LoadLocation(tc.zone)
		if err != nil {
			t.Fatal(err)
		}
		if got := localBoundary(tc.wall, location); !got.Equal(tc.utc) {
			t.Errorf("%s midnight %s: got %s, want %s", tc.zone, tc.wall, got, tc.utc)
		}
	}
}

func TestZoneMatchesPytzNames(t *testing.T) {
	for input, want := range map[string]string{"utc": "UTC", "aMERICA/new_york": "America/New_York", "us/eastern": "US/Eastern"} {
		if got := zone(input); got == nil || got.String() != want {
			t.Errorf("zone(%q) = %v, want %s", input, got, want)
		}
	}
	for _, invalid := range []string{"Local", "localtime", "not-a-zone"} {
		if zone(invalid) != nil {
			t.Errorf("%q should fall back to the stored zone", invalid)
		}
	}
}

func TestInvalidHour(t *testing.T) {
	start := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	for _, hour := range []any{nil, ""} {
		row := map[string]any{"year": int64(2026), "month": int64(1), "day": int64(1), "hour": hour}
		for _, period := range []string{"today", "monthly", "yearly"} {
			key, err := usageBucket(period, time.UTC, start, start.AddDate(0, 0, 1), row)
			if key != "" || (err != nil) != (period == "today") {
				t.Errorf("%s hour=%#v returned %q, %v", period, hour, key, err)
			}
		}
	}
}
