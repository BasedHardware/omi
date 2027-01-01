package rules_test

import (
	"math"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func TestTitleCapitalisesEachRunOfLetters(t *testing.T) {
	t.Parallel()
	for in, want := range map[string]string{
		"external_integration": "External_Integration", "news-and-information": "News-And-Information",
		"ab1cd": "Ab1Cd", "ALLCAPS": "Allcaps", "": "",
	} {
		if got := rules.Title(in); got != want {
			t.Fatalf("Title(%q) = %q, want %q", in, got, want)
		}
	}
	if got := rules.CapabilityTitle("my_new_cap"); got != "My New Cap" {
		t.Fatalf("CapabilityTitle = %q", got)
	}
	if got := rules.CategoryTitle("my-new-category"); got != "My New Category" {
		t.Fatalf("CategoryTitle = %q", got)
	}
}

func TestFloatJSONAlwaysWritesAFloatLiteral(t *testing.T) {
	t.Parallel()
	for in, want := range map[float64]string{
		4: "4.0", 0: "0.0", 4.5: "4.5", -2: "-2.0", 0.1: "0.1", 3.3333333333333335: "3.3333333333333335",
		1e16: "1e+16", 1234567: "1234567.0", 0.0001: "0.0001", 0.00001: "1e-05", 1.5e-7: "1.5e-07",
		123456789012345680: "1.2345678901234568e+17", 9999999999999998: "9999999999999998.0",
	} {
		if got := rules.FloatJSON(in); got != want {
			t.Fatalf("FloatJSON(%v) = %q, want %q", in, got, want)
		}
	}
	if got := rules.FloatJSON(math.NaN()); got != "null" {
		t.Fatalf("FloatJSON(NaN) = %q", got)
	}
}

func TestStampReadsStoredFormsAndWritesISO(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		in   any
		want string
	}{
		{"a Firestore timestamp", time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC), "2026-12-01T10:00:00Z"},
		{"a Firestore timestamp keeps microseconds, not nanoseconds", time.Date(2026, 12, 1, 10, 0, 0, 123456789, time.UTC), "2026-12-01T10:00:00.123456Z"},
		{"an isoformat string with an offset", "2026-12-01T10:00:00.500000+00:00", "2026-12-01T10:00:00.500000Z"},
		{"a str(datetime) string", "2026-12-01 10:00:00+00:00", "2026-12-01T10:00:00Z"},
		{"a Z suffix", "2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z"},
		{"another zone keeps its offset", "2026-12-01T10:00:00+05:30", "2026-12-01T10:00:00+05:30"},
		{"a naive string stays naive", "2026-12-01T10:00:00", "2026-12-01T10:00:00"},
		{"seconds since the epoch", float64(1700000000), "2023-11-14T22:13:20Z"},
		{"milliseconds since the epoch", float64(1700000000000), "2023-11-14T22:13:20Z"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			stamp, ok := rules.ParseStamp(c.in)
			if !ok || stamp.String() != c.want {
				t.Fatalf("ParseStamp = %q, %v; want %q", stamp.String(), ok, c.want)
			}
		})
	}
	for _, bad := range []any{"yesterday", true, nil, map[string]any{}} {
		if _, ok := rules.ParseStamp(bad); ok {
			t.Fatalf("ParseStamp(%v) should refuse", bad)
		}
	}
}
