package pyvalue

import (
	"testing"
	"time"
)

// TestInstant is utc_datetime on the forms that the recorded cases do not hold.
func TestInstant(t *testing.T) {
	t.Parallel()
	want := time.Date(2026, 12, 1, 10, 0, 0, 250000000, time.UTC)
	for _, v := range []any{want, "2026-12-01T10:00:00.250000+00:00", " 2026-12-01 10:00:00.25Z ", "2026-12-01T12:00:00.250+02:00", "2026-12-01T10:00:00.250000", 1796119200.25} {
		if at, ok := Instant(v); !ok || !at.Equal(want) {
			t.Errorf("%v: %v, %v", v, at, ok)
		}
	}
	for _, v := range []any{nil, "", "soon", true, int64(0), -1.5, 1e18, []any{}, "2026-12-01T10:00:00+24:00", "2026-12-01T10:00:00-24:00"} {
		if at, ok := Instant(v); ok {
			t.Errorf("%v read as %v", v, at)
		}
	}
}
