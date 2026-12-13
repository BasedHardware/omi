package appscatalog

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Unit is everything the apps catalog contributes to the API server: its fifteen read
// routes and the reasons it declares. Building it does no I/O.
func Unit(ports Ports) apix.Unit {
	return apix.Unit{Name: "apps-catalog", Routes: New(ports).Routes(), Reasons: Reasons()}
}
