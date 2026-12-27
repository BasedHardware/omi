package pyvalue

import (
	"testing"
	"time"
)

func TestDateTime(t *testing.T) {
	for input, want := range map[any]string{
		"2026-01-02T03:04:05.12+00:00":                      "2026-01-02T03:04:05.120000Z",
		"2026-01-02T03:04:05.123456789-0500":                "2026-01-02T03:04:05.123456-05:00",
		"2026-01-02 03:04:05":                               "2026-01-02T03:04:05",
		time.Date(2026, 1, 2, 3, 4, 5, 120000000, time.UTC): "2026-01-02T03:04:05.120000Z",
		"soon": "",
	} {
		if got := DateTime(input); got != want {
			t.Errorf("%v: got %q want %q", input, got, want)
		}
	}
}
