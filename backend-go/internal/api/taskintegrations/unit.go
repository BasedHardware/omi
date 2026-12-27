// Package taskintegrations mounts only the eight Slice 1 task integration routes on apix.
package taskintegrations

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	idempotencyHeader = "Idempotency-Key"
	generationHeader  = "X-Account-Generation"
	platformHeader    = "X-App-Platform"
	deviceHeader      = "X-Device-Id-Hash"
	debugHeader       = "X-Omi-Debug"

	reasonGeneration apix.Reason = "task_generation_mismatch"
	reasonConflict   apix.Reason = "task_receipt_conflict"
	reasonStale      apix.Reason = "task_snapshot_stale"
	reasonInvalid    apix.Reason = "task_snapshot_invalid"
	reasonMissing    apix.Reason = "task_intelligence_not_found"
	reasonDevice     apix.Reason = "task_device_scope"
	reasonStore      apix.Reason = "task_intelligence_store"
)

// Devices resolves platform and hash headers using the shared client-device contract.
type Devices func(platform, hash string) string

// Unit constructs the staged Slice 1 unit. Composition supplies the owning peer
// adapters and the shared client-device resolver.
func Unit(store Store, clk clock.Clock, resolve Devices) apix.Unit {
	s := service{clock: clk, devices: resolve}
	return apix.Unit{Name: "task-integrations", Routes: append(s.readRoutes(store), s.mutationRoutes(store)...), Reasons: Reasons()}
}

// Reasons returns the unit's closed metric label set.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonGeneration, reasonConflict, reasonStale, reasonInvalid,
		reasonMissing, reasonDevice, reasonStore}
}

type service struct {
	clock   clock.Clock
	devices Devices
}

func (s service) readRoutes(store PureRead) []apix.Route {
	debug := policy(apix.EffectPureRead, apix.BodyNone, debugHeader, platformHeader, deviceHeader)
	return append(statusRoutes(store), apix.Route{Method: "GET", Pattern: "/v1/task-intelligence/debug/evaluations/{evaluation_id}", Policy: debug,
		Handle: apix.Typed(s.decodeDebug, s.debug(store), document)})
}

func statusRoutes(store StatusReads) []apix.Route {
	read := policy(apix.EffectPureRead, apix.BodyNone)
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/task-integrations", Policy: read,
			Handle: apix.Typed(empty, readHandler(store.Status), body[Status])},
		{Method: "GET", Pattern: "/v1/task-integrations/default", Policy: read,
			Handle: apix.Typed(empty, readHandler(store.Default), body[Default])},
	}
}

// AttributionUnit exposes the two attribution receipts without feedback effects.
func AttributionUnit(store Store, clk clock.Clock) apix.Unit {
	write := policy(apix.EffectMutation, 1<<20, idempotencyHeader, generationHeader)
	write.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	write.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: "task-attribution", Reasons: Reasons(), Routes: service{clock: clk}.attribution(store, write)}
}

func (s service) attribution(store Store, write apix.Policy) []apix.Route {
	return []apix.Route{
		{Method: "POST", Pattern: "/v1/task-intelligence/interventions", Policy: write,
			Handle: apix.Typed(decodeMutation(Intervention), s.mutate(store.Intervene), document)},
		{Method: "POST", Pattern: "/v1/task-intelligence/outcomes", Policy: write,
			Handle: apix.Typed(decodeMutation(Outcome), s.mutate(store.Outcome), document)},
	}
}

// ContextUnit records task feedback and device-scoped matches.
func ContextUnit(store Store, clk clock.Clock) apix.Unit {
	svc := service{clock: clk, devices: DeviceID}
	routes := svc.contextRoutes(store)
	for i := range routes {
		routes[i].Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "task-context", Reasons: Reasons(), Routes: routes}
}

func (s service) contextRoutes(store Store) []apix.Route {
	write := policy(apix.EffectMutation, 1<<20, idempotencyHeader, generationHeader)
	snapshot := policy(apix.EffectMutation, 1<<20, idempotencyHeader, generationHeader, platformHeader, deviceHeader)
	return []apix.Route{
		{Method: "POST", Pattern: "/v1/task-intelligence/feedback", Policy: write,
			Handle: apix.Typed(decodeMutation(Feedback), s.mutate(store.Feedback), document)},
		{Method: "PUT", Pattern: "/v1/task-intelligence/context-snapshot", Policy: snapshot,
			Handle: apix.Typed(s.decodeSnapshot(ContextSnapshot), s.snapshot(store), document)},
	}
}

func (s service) mutationRoutes(store Store) []apix.Route {
	write := policy(apix.EffectMutation, 1<<20, idempotencyHeader, generationHeader)
	snapshot := policy(apix.EffectMutation, 1<<20, idempotencyHeader, generationHeader, platformHeader, deviceHeader)
	routes := append(s.attribution(store, write), s.contextRoutes(store)...)
	return append(routes,
		apix.Route{Method: "PUT", Pattern: "/v1/task-intelligence/open-loop-snapshot", Policy: snapshot,
			Handle: apix.Typed(s.decodeSnapshot(OpenLoopSnapshot), s.snapshot(store), document)},
	)
}

func policy(effect apix.Effect, maxBody int64, headers ...string) apix.Policy {
	return apix.Policy{Effect: effect, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, JSONBody: maxBody != apix.BodyNone, Headers: headers, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems}
}

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func (s service) debug(store PureRead) func(context.Context, apix.Call, DebugRequest) (Document, error) {
	return func(ctx context.Context, call apix.Call, input DebugRequest) (Document, error) {
		input.Now = now(s.clock)
		record, err := store.Debug(ctx, call, input)
		return record, mapError(err)
	}
}

func (s service) snapshot(store Store) func(context.Context, apix.Call, SnapshotRequest) (Document, error) {
	return func(ctx context.Context, call apix.Call, input SnapshotRequest) (Document, error) {
		input.Now = now(s.clock)
		record, err := store.Snapshot(ctx, call, input)
		return record, mapError(err)
	}
}

type mutation func(context.Context, apix.Call, Mutation) (Document, error)

func (s service) mutate(fn mutation) mutation {
	return func(ctx context.Context, call apix.Call, input Mutation) (Document, error) {
		input.Now = now(s.clock)
		record, err := fn(ctx, call, input)
		return record, mapError(err)
	}
}

func now(c clock.Clock) time.Time { return c.Now().UTC().Truncate(time.Microsecond) }

func readHandler[T any](read func(context.Context, apix.Call) (T, error)) func(context.Context, apix.Call, struct{}) (T, error) {
	return func(ctx context.Context, call apix.Call, _ struct{}) (T, error) {
		result, err := read(ctx, call)
		return result, mapError(err)
	}
}

func body[T any](out T) apix.Output { return apix.Output{Body: out} }

func document(out Document) apix.Output {
	return apix.Output{Body: Wire(out)}
}

func mapError(err error) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, ErrLinkGeneration):
		return refuse(409, reasonGeneration, "Recommendation generation mismatch.")
	case errors.Is(err, ErrGeneration):
		return refuse(409, reasonGeneration, "account generation mismatch")
	case errors.Is(err, ErrConflict):
		return refuse(409, reasonConflict, "Idempotency conflict detected.")
	case errors.Is(err, ErrStale):
		return refuse(409, reasonStale, "Stale snapshot state detected.")
	case errors.Is(err, ErrInvalidWindow):
		return refuse(422, reasonInvalid, "Snapshot validation failed.")
	case errors.Is(err, ErrIntervention):
		return refuse(404, reasonMissing, "Intervention not found")
	case errors.Is(err, ErrChain):
		return refuse(404, reasonMissing, "Attribution chain not found")
	case errors.Is(err, ErrEvaluation):
		return refuse(404, reasonMissing, "Evaluation not found")
	case errors.Is(err, ErrHidden):
		return refuse(404, reasonMissing, "Not found")
	case errors.Is(err, ErrDeviceMissing):
		return refuse(422, reasonDevice, "X-App-Platform and X-Device-Id-Hash are required for device-scoped state")
	case errors.Is(err, ErrDeviceMismatch):
		return refuse(403, reasonDevice, "Device scope mismatch")
	case errors.Is(err, apix.ErrAccountErased):
		return apix.ErrAccountErased
	case errors.Is(err, ErrPeerUnavailable):
		return refuse(503, reasonStore, "Service unavailable")
	case errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
		return err
	default:
		return &apix.Error{Status: 500, Reason: reasonStore, Raw: []byte("Internal Server Error"),
			Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
}

func refuse(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}
