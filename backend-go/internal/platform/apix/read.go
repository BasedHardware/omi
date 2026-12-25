package apix

import (
	"context"
	"slices"
)

// FirstPartyReadPolicy builds a bodyless, deletion-gated tenant read.
// Set Effect explicitly if the handler populates a cache or records activity.
func FirstPartyReadPolicy(domain DataDomain, auth []AuthClass, rate RateLimit) Policy {
	return Policy{Effect: EffectPureRead, Auth: slices.Clone(auth), Deletion: GateEnforced, RateLimit: rate,
		Timeout: TimeoutDefault, MaxBodyBytes: BodyNone, Surface: SurfaceFirstPartyApp, DataDomain: domain}
}

// NoInputJSON adapts a request with no decoded parameters to a JSON response.
func NoInputJSON[T any](fn func(context.Context, Call) (T, error)) HandlerFunc {
	return Typed(func(Input) (struct{}, *Error) { return struct{}{}, nil },
		func(ctx context.Context, c Call, _ struct{}) (T, error) { return fn(ctx, c) },
		func(body T) Output { return Output{Body: body} })
}
