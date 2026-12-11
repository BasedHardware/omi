// Package users binds settings handlers to the shared HTTP shell.
package users

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Unit returns the users route family and its declared reasons.
func Unit(p Ports) apix.Unit {
	return apix.Unit{Name: "users", Routes: p.routes(), Reasons: Reasons()}
}
