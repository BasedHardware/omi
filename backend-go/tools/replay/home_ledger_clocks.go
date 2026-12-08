package main

import (
	"math"
	"time"
)

const homeTerminalTTLSeconds = 26 * 60 * 60

func validHomeLedgerClocks(run *observation, path string) bool {
	if run == nil || !timestampPreserved(run, path, "end_at") {
		return false
	}
	row, ok := run.Derived[path].(map[string]any)
	if !ok || row["stage"] != "done" || row["terminal"] != true {
		return false
	}
	end := unixSecondNumber(row["end_at"])
	ready := unixSecondNumber(row["home_ready_at"])
	done := unixSecondNumber(row["episode_done_at"])
	updated := unixSecondNumber(row["updated_at"])
	if !(end > 0 && end <= ready && ready <= done && done <= updated) ||
		!validUnixSecondValue(run, row["home_ready_at"]) ||
		!validUnixSecondValue(run, row["episode_done_at"]) ||
		!validUnixSecondValue(run, row["updated_at"]) {
		return false
	}
	expiryText, ok := timestampText(row["expires_at"])
	if !ok {
		return false
	}
	expiry, err := time.Parse(time.RFC3339Nano, expiryText)
	if err != nil {
		return false
	}
	// The Firestore ledger writer rounds the expiry to microsecond precision.
	seconds, fraction := math.Modf(updated + homeTerminalTTLSeconds)
	expected := time.Unix(int64(seconds), int64(math.RoundToEven(fraction*1e6))*int64(time.Microsecond))
	return expiry.Equal(expected)
}
