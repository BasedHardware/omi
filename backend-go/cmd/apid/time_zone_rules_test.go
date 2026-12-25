package main

import (
	"testing"
	"time"
)

// Three provinces kept summer time in autumn 2026. Go reads the system's zone files before the
// embedded copy, so this checks the machine running the test. The images get theirs from the
// distroless base; the copy embedded by Go 1.27 (2026c) is still an hour off for Winnipeg.
func TestProvincesThatKeptSummerTime(t *testing.T) {
	for name, hours := range map[string]int{"America/Vancouver": -7, "America/Edmonton": -6, "America/Winnipeg": -5} {
		zone, err := time.LoadLocation(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, offset := time.Date(2026, 12, 25, 12, 0, 0, 0, zone).Zone(); offset != hours*60*60 {
			t.Errorf("%s is UTC%+d on 25 December 2026, want UTC%+d: this machine's zone data is older than 2026e", name, offset/3600, hours)
		}
	}
}
