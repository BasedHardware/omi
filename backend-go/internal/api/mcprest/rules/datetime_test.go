package rules

import (
	"testing"
	"time"
)

func TestISOAgainstPython311(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		raw, wire string
		aware     bool
	}{
		{"2026-01-01", "2026-01-01T00:00:00", false},
		{"2026-W01-5", "2026-01-02T00:00:00", false},
		{"2026W015", "2026-01-02T00:00:00", false},
		{"20260101T123456+0102", "2026-01-01T12:34:56+01:02", true},
		{"2026-01-01🙂01:02:03,500+01:02:03", "2026-01-01T01:02:03.500000+01:02:03", true},
		{"2026-01-01T00:00:00.000000123+00:00", "2026-01-01T00:00:00+00:00", true},
		{"2026-01-01 12:30+01:99", "2026-01-01T12:30:00+02:39", true},
		{"2026-01-01T00:00:00+00:00:01.5", "2026-01-01T00:00:00+00:00:01.500000", true},
		{"2026-01-01T00:00:00-00:00:01.5", "2026-01-01T00:00:00-00:00:01.500000", true},
	} {
		d, ok := ParseISO(tc.raw)
		if !ok || d.ISOFormat() != tc.wire || d.Aware != tc.aware {
			t.Errorf("%q: got %q (aware=%v, ok=%v), want %q", tc.raw, d.ISOFormat(), d.Aware, ok, tc.wire)
		}
	}
	for _, raw := range []string{"", "2026-Waa-2", "2025-W53-1", "0000-01-01", "2026-02-30", "2026-01-01T00:00:00+24:00", "2026-01-01T25:00:00Z", "yesterday"} {
		if d, ok := ParseISO(raw); ok {
			t.Errorf("accepted %q as %+v", raw, d)
		}
	}
}

func TestPydanticDateTimeAndInstant(t *testing.T) {
	t.Parallel()
	for raw, wire := range map[string]string{
		"2026-01-01":                  "2026-01-01T00:00:00",
		"2026-01-01t00:00z":           "2026-01-01T00:00:00+00:00",
		"2026-01-01_00:00+0100":       "2026-01-01T00:00:00+01:00",
		"2026-03-31T23:59:59.5-07:00": "2026-03-31T23:59:59.500000-07:00",
		"1735689600000":               "2025-01-01T00:00:00+00:00",
		"2026-01-01T00:00:00−01:00":   "2026-01-01T00:00:00-01:00",
	} {
		d, ok := ParseDateTime(raw)
		if !ok || d.ISOFormat() != wire {
			t.Errorf("%q: got %q, want %q", raw, d.ISOFormat(), wire)
		}
	}
	for _, raw := range []string{"2026-01-01T00:00+01", "2026-01-01T00:00+03:60", "1e3", " 20260101 ", "0x1.0p0"} {
		if _, ok := ParseDateTime(raw); ok {
			t.Errorf("accepted %q", raw)
		}
	}
	d, ok := ParseISO("2026-01-01T00:00:03+00:00:01.5")
	if want := time.Date(2026, 1, 1, 0, 0, 1, 500000000, time.UTC); !ok || !d.Instant().Equal(want) {
		t.Fatalf("instant %s want %s", d.Instant(), want)
	}
}

func TestDueDateSingleZone(t *testing.T) {
	t.Parallel()
	for _, raw := range []string{"2026-01-01T00:00z+0100", "2026-01-01T00:00Z0100", "2026-01-01T00:00+01:0:"} {
		if _, ok := ParseDateTime(raw); ok {
			t.Errorf("accepted %q", raw)
		}
	}
}
