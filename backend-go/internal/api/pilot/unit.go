package pilot

import (
	"context"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Store binds the fixture's activity and historical memory operations to the caller.
type Store interface {
	RegisterDevice(context.Context, apix.Call, Device) error
	ListMemories(context.Context, apix.Call, ListRequest) ([]Memory, error)
}

const reasonRefused apix.Reason = "pilot_refused"

// Reasons lists the fixture refusals recorded by the shell.
func Reasons() []apix.Reason { return []apix.Reason{reasonRefused} }

// Unit exposes the parity fixture. Both routes register the device before validation.
func Unit(store Store) apix.Unit {
	list := apix.Policy{
		Effect: apix.EffectMutation,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories,
		Headers: []string{"X-App-Platform", "X-Device-Id-Hash", "X-App-Version"},
	}
	create := list
	create.MaxBodyBytes = 1 << 20
	create.JSONBody = true
	return apix.Unit{Name: "pilot", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v3/memories", Policy: list, Handle: withDevice(store, func(ctx context.Context, call apix.Call, in apix.Input, device Device) (*Reply, error) {
			req, refused := DecodeList(in.Query, device)
			if refused != nil {
				return refused, nil
			}
			rows, err := store.ListMemories(ctx, call, req)
			if err != nil {
				return nil, err
			}
			return ListReply(rows)
		})},
		{Method: "POST", Pattern: "/v3/memories", Policy: create, Handle: withDevice(store, func(_ context.Context, _ apix.Call, in apix.Input, _ Device) (*Reply, error) {
			return DecodeCreate(in.Body), nil
		})},
	}}
}

func withDevice(store Store, handle func(context.Context, apix.Call, apix.Input, Device) (*Reply, error)) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		device := Device{Platform: in.Header("X-App-Platform"), Hash: in.Header("X-Device-Id-Hash"), Version: in.Header("X-App-Version")}
		if err := store.RegisterDevice(ctx, call, device); err != nil {
			return apix.Output{}, err
		}
		reply, err := handle(ctx, call, in, device)
		if err != nil {
			return apix.Output{}, err
		}
		out := apix.Output{Status: reply.Status, Header: reply.Header, Body: json.RawMessage(reply.Body)}
		if reply.Status >= 400 {
			out.Reason = reasonRefused
		}
		return out, nil
	}
}
