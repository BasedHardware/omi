package folders

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Unit is everything the folders unit contributes to the API server: its nine routes and
// the reasons it declares. Building it does no I/O.
func Unit(ports Ports) apix.Unit {
	return apix.Unit{Name: "folders", Routes: New(ports).Routes(), Reasons: Reasons()}
}
