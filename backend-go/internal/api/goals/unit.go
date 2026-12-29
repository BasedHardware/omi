package goals

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// InvalidStoredGoal selects the plain-text response of a failed model validation.
type InvalidStoredGoal struct{}

// Unit declares the goal and score routes.
func Unit(store Store) (apix.Unit, error) {
	const root = "/v1/goals"
	const item = root + "/{goal_id}"
	read := func(path string, op Query) apix.Route {
		return apix.Route{Method: "GET", Pattern: path, Policy: policy(apix.EffectPureRead, false, false),
			Handle: apix.Typed(func(in apix.Input) (Read, *apix.Error) { return decodeRead(in, op) }, store.Read,
				func(value any) apix.Output {
					if _, invalid := value.(InvalidStoredGoal); invalid {
						return apix.Output{Status: 500, Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}, Stream: func(_ context.Context, w apix.StreamWriter) error {
							_, err := w.Write([]byte("Internal Server Error"))
							return err
						}}
					}
					if value == nil {
						value = (*struct{})(nil)
					}
					return apix.Output{Body: readWire(value)}
				})}
	}
	write := func(method, path string, op Command, body, canonical bool) apix.Route {
		return apix.Route{Method: method, Pattern: path, Policy: policy(apix.EffectMutation, body, canonical),
			Handle: apix.Typed(func(in apix.Input) (Write, *apix.Error) { return decodeWrite(in, op, body, canonical) },
				store.Write,
				func(value Document) apix.Output { return apix.Output{Body: value} })}
	}
	return apix.Unit{Name: "goals", Reasons: Reasons(), Routes: []apix.Route{
		read(root, Current), read(root+"/all", List), read(root+"/canonical/list", List),
		read(item, Get), read(item+"/detail", Detail), read(item+"/history", History), read(item+"/progress-events", Events),
		read("/v1/daily-score", DailyScore), read("/v1/scores", Scores),
		write("POST", root, Create, true, false), write("POST", root+"/canonical", Create, true, true),
		write("PATCH", item, Patch, true, false), write("PATCH", item+"/progress", Progress, false, false),
		write("DELETE", item, Delete, false, false), write("POST", item+"/focus", Focus, true, true),
		write("DELETE", item+"/focus", Unfocus, false, true), write("POST", item+"/lifecycle", Lifecycle, true, true),
		write("POST", item+"/progress-events", Append, true, true),
	}}, nil
}

func policy(effect apix.Effect, body, canonical bool) apix.Policy {
	p := apix.Policy{
		Effect: effect,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems,
	}
	if body {
		p.MaxBodyBytes = 1 << 20
		p.JSONBody = true
	}
	if canonical {
		p.Headers = []string{"Idempotency-Key", "X-Account-Generation"}
	}
	return p
}

// Convert measurements only at the HTTP boundary. Stored counters remain integers.
func readWire(value any) any {
	switch v := value.(type) {
	case float64:
		return apix.Float(v)
	case Document:
		out := make(Document, len(v))
		for k, field := range v {
			out[k] = readWire(field)
		}
		return out
	case []Document:
		out := make([]any, len(v))
		for i, row := range v {
			out[i] = readWire(row)
		}
		return out
	default:
		return value
	}
}
