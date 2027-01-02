package main

import (
	"os"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
)

var wholePercent = regexp.MustCompile(`^[0-9]{1,3}$`)

// sealOwnerPercent is config.record_seal_owner.percent. An unclear value
// leaves new recordings with the Python sealer.
func sealOwnerPercent() float64 {
	switch strings.ToLower(strings.TrimSpace(os.Getenv("GO_RECORD_SEAL_OWNER_ENABLED"))) {
	case "1", "true", "on", "yes":
	default:
		return 0
	}
	if !captureconfig.DefaultOn(os.Getenv("GO_RECORD_SEAL")) || !captureconfig.DefaultOn(os.Getenv("GO_RECORDING_SHADOW")) {
		return 0
	}
	raw := strings.TrimSpace(os.Getenv("GO_RECORD_SEAL_OWNER_PERCENT"))
	percent, err := strconv.Atoi(raw)
	if err != nil || !wholePercent.MatchString(raw) || percent > 100 {
		return 0
	}
	return float64(percent)
}
