package usernotifications

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Reasons lists the unit's closed response reasons.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonRange, reasonSuperseded, reasonTimeZoneWrite}
}
