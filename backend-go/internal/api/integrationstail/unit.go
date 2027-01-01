// Package integrationstail declares the unmounted integration routes.
package integrationstail

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Ports supplies request-scoped capabilities. Provider errors may be safe apix errors.
type Ports struct {
	Clock     clock.Clock
	Calendar  CalendarStore
	Google    Google
	Jobs      Jobs
	Imports   Imports
	Messaging Messaging
	Settings  Settings
	Hooks     map[string]Webhook
	State     State
	X         X
}

const failed apix.Reason = "integration_rejected"

// Reasons lists the unit's refusals beyond those provided by the shell.
func Reasons() []apix.Reason { return []apix.Reason{failed} }

func reject(status int, detail any) *apix.Error {
	return &apix.Error{Status: status, Reason: failed, Detail: detail}
}
func invalid() *apix.Error {
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body"}, Msg: "Invalid request"})
}
func body[T any](v T) apix.Output { return apix.Output{Body: v} }
func query(in apix.Input, key, def string) string {
	v := in.Query(key)
	if len(v) > 0 {
		return v[len(v)-1]
	}
	return def
}
func route(method, path string, size int64, h apix.HandlerFunc) apix.Route {
	return apix.Route{Method: method, Pattern: path, Handle: h, Policy: apix.Policy{
		Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: size,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile}}
}
func limited(r apix.Route, name string, n int, window time.Duration, outage apix.RateOutage) apix.Route {
	r.Policy.RateLimit = apix.RateLimit{Name: name, Max: n, Window: window, Subject: apix.SubjectUID, Outage: outage}
	return r
}

// Unit constructs the dark unit without starting workers or contacting providers.
func Unit(p Ports) apix.Unit {
	routes := p.calendarRoutes()
	routes = append(routes, onboardingRoutes(p.Calendar, p.Clock)...)
	routes = append(routes, p.importRoutes()...)
	routes = append(routes, p.messageRoutes()...)
	routes = append(routes, p.xRoutes()...)
	return apix.Unit{Name: "integrationstail", Reasons: Reasons(), Routes: routes}
}
