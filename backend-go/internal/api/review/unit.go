// Package review serves staged owner-scoped Review reads.
package review

import (
	"context"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const disabled apix.Reason = "review_surface_disabled"

// Reasons lists Review-specific admission refusals.
func Reasons() []apix.Reason { return []apix.Reason{disabled} }

// Unit binds the implemented Review reads to the API shell.
func Unit(reader Reader, enabled, openLoops bool) apix.Unit {
	policy := apix.Policy{
		Auth:      []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion:  apix.GateEnforced,
		RateLimit: apix.RateLimit{Name: "review:read", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow},
		Timeout:   apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
	}
	return apix.Unit{Name: "review", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/entities", Policy: policy, Handle: apix.Typed(
			func(in apix.Input) (struct{}, *apix.Error) {
				if !enabled {
					return struct{}{}, disabledError()
				}
				values := in.Query("type")
				if len(values) == 0 {
					return struct{}{}, apix.Invalid(apix.Issue{Loc: []any{"query", "type"}, Type: "missing", Msg: "Field required"})
				}
				value := values[len(values)-1]
				if value != "project" {
					return struct{}{}, apix.Invalid(apix.Issue{Loc: []any{"query", "type"}, Type: "literal_error", Msg: "Input should be 'project'", Input: value})
				}
				return struct{}{}, nil
			},
			func(ctx context.Context, call apix.Call, _ struct{}) ([]Entity, error) {
				return reader.Projects(ctx, call)
			},
			func(rows []Entity) apix.Output { return apix.Output{Body: map[string][]Entity{"entities": rows}} },
		)},
		{Method: "GET", Pattern: "/v1/review/open-loops", Policy: policy, Handle: apix.Typed(
			func(in apix.Input) (*time.Location, *apix.Error) {
				if !enabled {
					return nil, disabledError()
				}
				values := in.Query("time_zone")
				if len(values) == 0 {
					return nil, nil
				}
				value := values[len(values)-1]
				if utf8.RuneCountInString(value) > 64 {
					return nil, apix.Invalid(apix.Issue{Loc: []any{"query", "time_zone"}, Type: "string_too_long", Msg: "String should have at most 64 characters", Input: value})
				}
				return ParseZone(value), nil
			},
			func(ctx context.Context, call apix.Call, zone *time.Location) ([]Card, error) {
				if !openLoops {
					return []Card{}, nil
				}
				return reader.OpenLoops(ctx, call, zone)
			},
			func(rows []Card) apix.Output { return apix.Output{Body: map[string][]Card{"cards": rows}} },
		)},
	}}
}

func disabledError() *apix.Error {
	return &apix.Error{Status: 404, Reason: disabled, Detail: string(disabled)}
}

// ParseZone accepts IANA names without consulting the process's local zone.
func ParseZone(s string) *time.Location {
	if s == "" || s == "Local" {
		return nil
	}
	zone, err := time.LoadLocation(s)
	if err != nil {
		return nil
	}
	return zone
}
