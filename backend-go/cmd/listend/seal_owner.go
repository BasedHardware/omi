package main

import (
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

var wholePercent = regexp.MustCompile(`^[0-9]{1,3}$`)

// sealOwnerPercent is config.record_seal_owner.percent. An unclear value
// leaves new recordings with the Python sealer.
func sealOwnerPercent() float64 {
	word := func(key string) string { return strings.ToLower(strings.TrimSpace(os.Getenv(key))) }
	falseWords := []string{"0", "false", "off", "no"}
	if !slices.Contains([]string{"1", "true", "on", "yes"}, word("GO_RECORD_SEAL_OWNER_ENABLED")) ||
		slices.Contains(falseWords, word("GO_RECORD_SEAL")) || slices.Contains(falseWords, word("GO_RECORDING_SHADOW")) {
		return 0
	}
	raw := strings.TrimSpace(os.Getenv("GO_RECORD_SEAL_OWNER_PERCENT"))
	percent, err := strconv.Atoi(raw)
	if err != nil || !wholePercent.MatchString(raw) || percent > 100 {
		return 0
	}
	return float64(percent)
}
