// Package review serves staged owner-scoped Review reads.
package review

import (
	"context"
	"path"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	disabled            apix.Reason = "review_surface_disabled"
	malformedProjection apix.Reason = "review_projection_malformed"
)

// Reasons lists Review's serving and staging refusals.
func Reasons() []apix.Reason {
	return []apix.Reason{
		disabled, malformedProjection, EntityRead, invalidChangeCursor, reviewGateBusy, spacesDisabled, spaceNotFound, spaceNotCellServed,
		directoryUnavailable, cellUnavailable, cellContention, resyncRequired,
	}
}

// Unit binds the implemented Review reads to the API shell.
func Unit(reader Reader, enabled, openLoops bool) apix.Unit {
	const projects = "/v1/entities"
	const loops = "/v1/review/open-loops"
	unit := apix.Unit{Name: "review", Reasons: []apix.Reason{disabled, malformedProjection, EntityRead}}
	if !enabled {
		unit.Routes = []apix.Route{disabledRoute(entitiesPath, disabledError), disabledRoute(projects, disabledError), disabledRoute(loops, disabledError)}
		return unit
	}
	policy := feedPolicy("review:read", 120, time.Hour)
	unit.Routes = []apix.Route{
		entityRoute(reader),
		{Method: "GET", Pattern: projects, Policy: policy, Handle: apix.Typed(
			func(in apix.Input) (struct{}, *apix.Error) {
				values := in.Query("type")
				if len(values) == 0 {
					return struct{}{}, apix.Invalid(apix.Issue{Loc: []any{"query", "type"}, Type: "missing", Msg: "Field required"})
				}
				value := values[len(values)-1]
				if value != "project" {
					return struct{}{}, invalidQuery("type", "literal_error", "Input should be 'project'", value,
						map[string]any{"expected": "'project'"})
				}
				return struct{}{}, nil
			},
			func(ctx context.Context, call apix.Call, _ struct{}) ([]Entity, error) {
				return reader.Projects(ctx, call)
			},
			func(rows []Entity) apix.Output { return apix.Output{Body: map[string][]Entity{"entities": rows}} },
		)},
		{Method: "GET", Pattern: loops, Policy: policy, Handle: apix.Typed(
			func(in apix.Input) (*time.Location, *apix.Error) {
				values := in.Query("time_zone")
				if len(values) == 0 {
					return nil, nil
				}
				value := values[len(values)-1]
				const maxZoneLength = 64
				if utf8.RuneCountInString(value) > maxZoneLength {
					return nil, invalidQuery("time_zone", "string_too_long", "String should have at most 64 characters", value,
						map[string]any{"max_length": maxZoneLength})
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
	}
	return unit
}

func disabledError() *apix.Error {
	return &apix.Error{Status: 404, Reason: disabled, Detail: string(disabled)}
}

func invalidQuery(field, kind, message, value string, ctx map[string]any) *apix.Error {
	return &apix.Error{
		Status: 422, Reason: apix.ReasonInvalidRequest,
		Detail: []map[string]any{{
			"loc": []string{"query", field}, "type": kind, "msg": message, "input": value, "ctx": ctx,
		}},
	}
}

// MalformedProjection answers as FastAPI does when a stored record cannot be projected.
func MalformedProjection() *apix.Error {
	return &apix.Error{
		Status: 500, Reason: malformedProjection, Raw: []byte("Internal Server Error"),
		Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
	}
}

// ParseZone accepts IANA names without consulting the process's local zone.
func ParseZone(s string) *time.Location {
	if s == "" || s == "Local" || path.Clean(s) != s {
		return nil
	}
	zone, err := time.LoadLocation(s)
	if err != nil {
		return nil
	}
	return zone
}

// OpenLoopsEnabled mirrors config.open_loops for the server and parity fixtures.
func OpenLoopsEnabled(value string) bool {
	switch strings.ToLower(strings.TrimSpace(value)) {
	case "0", "false", "off", "no":
		return false
	default:
		return true
	}
}
