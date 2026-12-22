// Package edge is the edge API unit: health, the static map proxy, metrics, the retired
// client contracts, the proactivity stubs, client flags and trends. It writes no tenant
// data. It is the reference API unit: routes.go states each route's full policy, the
// handlers are thin, decisions are in rules, and everything that leaves the process is a
// port in ports.go. Design and Python citations: docs/ports/edge/DESIGN.md.
package edge

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Name is the unit's name: its directory under internal/api and its metric label.
const Name = "edge"

// Unit returns the unit's routes and reasons. Building it does no I/O.
func Unit(p Ports) apix.Unit {
	return apix.Unit{Name: Name, Routes: routes(handlers{p: p, recent: newRecentTrends()}), Reasons: Reasons()}
}
