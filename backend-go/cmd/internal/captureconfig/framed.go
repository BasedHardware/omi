package captureconfig

import (
	"strconv"
	"strings"
)

// FramedPercent reads the same raw pack rollout for writers and receipt readers.
func FramedPercent(lookup lookupEnv) float64 {
	return CustodyPercent(lookup, "AUDIO_CUSTODY_FRAMED_PERCENT")
}

// CustodyPercent treats invalid cohorts as off.
func CustodyPercent(lookup lookupEnv, key string) float64 {
	raw, _ := lookup(key)
	percent, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err == nil && percent > 0 && percent <= 100 {
		return percent
	}
	return 0
}
