package phonecalls

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Unit is everything the phone-calls unit contributes to the API server: its six routes
// and the reasons it declares. Building it does no I/O.
func Unit(ports Ports) apix.Unit {
	return apix.Unit{Name: "phone-calls", Routes: New(ports).Routes(), Reasons: Reasons()}
}
