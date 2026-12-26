package usernotifications

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// InvalidStoredOrder marks an incomparable stored registration order.
const InvalidStoredOrder apix.Reason = "invalid_stored_registration_order"

// Reasons lists the unit's closed response reasons.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonRange, reasonSuperseded, reasonTimeZoneWrite, InvalidStoredOrder}
}
