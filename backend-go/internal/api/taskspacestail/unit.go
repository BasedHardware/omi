// Package taskspacestail declares the unmounted task, space and Wrapped routes.
package taskspacestail

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document holds wire fields with a dynamic schema.
type Document = map[string]any

// Dependencies supplies all effects and configuration at composition time.
type Dependencies struct {
	Store           Integrations
	State           OAuthState
	Providers       map[string]Provider
	BaseURL         string
	ClientIDs       map[string]string
	Recommendations Recommendations
	Sweep           Sweeper
	Spaces          Spaces
	Wrapped         Wrapped
	Compute         Compute
}

const rejected apix.Reason = "tail_rejected"

// Reasons lists the unit's closed metric labels.
func Reasons() []apix.Reason { return []apix.Reason{rejected} }
func refuse(status int, detail any) *apix.Error {
	return &apix.Error{Status: status, Detail: detail, Reason: rejected}
}

func invalid(where, field string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{where, field}, Msg: "Invalid value"})
}

func last(in apix.Input, key string) string {
	v := in.Query(key)
	if len(v) == 0 {
		return ""
	}
	return v[len(v)-1]
}

func decode(in apix.Input, dst any, strict bool) bool {
	if !json.Valid(in.Body) || !strings.HasPrefix(strings.TrimSpace(string(in.Body)), "{") {
		return false
	}
	dec := json.NewDecoder(strings.NewReader(string(in.Body)))
	dec.UseNumber()
	if strict {
		dec.DisallowUnknownFields()
	}
	return dec.Decode(dst) == nil
}

func policy(body bool) apix.Policy {
	p := apix.Policy{
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, Effect: apix.EffectMutation, Timeout: apix.TimeoutDefault,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems,
		RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone,
	}
	if body {
		p.MaxBodyBytes = 1 << 20
	}
	return p
}

func limit(name string, maximum int, window time.Duration) apix.RateLimit {
	return apix.RateLimit{Name: name, Max: maximum, Window: window, Subject: apix.SubjectUID, Outage: apix.OutageAllow}
}

func route[T any](method, path string, p apix.Policy, parse func(apix.Input) (T, *apix.Error), handle func(context.Context, apix.Call, T) (apix.Output, error)) apix.Route {
	return apix.Route{Method: method, Pattern: path, Policy: p, Handle: apix.Typed(parse, handle, func(out apix.Output) apix.Output { return out })}
}

func body(v any) apix.Output { return apix.Output{Body: v} }

// Unit constructs the routes without mounting them or opening connections.
func Unit(d Dependencies) apix.Unit {
	routes := d.integrations()
	routes = append(routes, d.intelligence()...)
	routes = append(routes, d.Spaces.routes()...)
	routes = append(routes, d.wrappedRoute())
	return apix.Unit{Name: "taskspacestail", Reasons: Reasons(), Routes: routes}
}
