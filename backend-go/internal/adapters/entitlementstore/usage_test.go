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
