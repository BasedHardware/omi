// Package httpunit mounts only the eight Slice 1 task integration routes on apix.
package httpunit

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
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
func Unit(store *taskintegrationsstore.Store, clk clock.Clock, resolve Devices) apix.Unit {
	s := service{store: store, clock: clk, devices: resolve}
	return apix.Unit{Name: "task-integrations", Routes: s.routes(), Reasons: Reasons()}
}

// Reasons returns the unit's closed metric label set.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonGeneration, reasonConflict, reasonStale, reasonInvalid,
		reasonMissing, reasonDevice, reasonStore}
}

type service struct {
	store   *taskintegrationsstore.Store
	clock   clock.Clock
	devices Devices
}

func (s service) routes() []apix.Route {
	read := policy(apix.BodyNone)
	debug := policy(apix.BodyNone, debugHeader, platformHeader, deviceHeader)
	write := policy(1<<20, idempotencyHeader, generationHeader)
	snapshot := policy(1<<20, idempotencyHeader, generationHeader, platformHeader, deviceHeader)
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/task-integrations", Policy: read,
			Handle: apix.Typed(empty, readHandler(s.store.Status), body[taskintegrationsstore.Status])},
		{Method: "GET", Pattern: "/v1/task-integrations/default", Policy: read,
			Handle: apix.Typed(empty, readHandler(s.store.Default), body[taskintegrationsstore.Default])},
		{Method: "GET", Pattern: "/v1/task-intelligence/debug/evaluations/{evaluation_id}", Policy: debug,
			Handle: apix.Typed(s.decodeDebug, s.debug, document)},
		{Method: "POST", Pattern: "/v1/task-intelligence/interventions", Policy: write,
			Handle: apix.Typed(decodeMutation(taskintegrations.Intervention), s.mutate(s.store.Intervene), document)},
		{Method: "POST", Pattern: "/v1/task-intelligence/feedback", Policy: write,
			Handle: apix.Typed(decodeMutation(taskintegrations.Feedback), s.mutate(s.store.Feedback), document)},
		{Method: "POST", Pattern: "/v1/task-intelligence/outcomes", Policy: write,
			Handle: apix.Typed(decodeMutation(taskintegrations.Outcome), s.mutate(s.store.Outcome), document)},
		{Method: "PUT", Pattern: "/v1/task-intelligence/context-snapshot", Policy: snapshot,
			Handle: apix.Typed(s.decodeSnapshot(taskintegrations.ContextSnapshot), s.snapshot, document)},
		{Method: "PUT", Pattern: "/v1/task-intelligence/open-loop-snapshot", Policy: snapshot,
			Handle: apix.Typed(s.decodeSnapshot(taskintegrations.OpenLoopSnapshot), s.snapshot, document)},
	}
}

func policy(maxBody int64, headers ...string) apix.Policy {
	return apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, Headers: headers, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems}
}

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func (s service) debug(ctx context.Context, call apix.Call, input taskintegrationsstore.DebugRequest) (taskintegrations.Document, error) {
	input.Now = now(s.clock)
	record, err := s.store.Debug(ctx, call, input)
	return record, mapError(err)
}

func (s service) snapshot(ctx context.Context, call apix.Call, input taskintegrationsstore.SnapshotRequest) (taskintegrations.Document, error) {
	input.Now = now(s.clock)
	record, err := s.store.Snapshot(ctx, call, input)
	return record, mapError(err)
}

type mutation func(context.Context, apix.Call, taskintegrationsstore.Mutation) (taskintegrations.Document, error)

func (s service) mutate(fn mutation) mutation {
	return func(ctx context.Context, call apix.Call, input taskintegrationsstore.Mutation) (taskintegrations.Document, error) {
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

func document(out taskintegrations.Document) apix.Output {
	return apix.Output{Body: taskintegrations.Wire(out)}
}

func mapError(err error) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, taskintegrationsstore.ErrGeneration):
		return refuse(409, reasonGeneration, "account generation mismatch")
	case errors.Is(err, taskintegrationsstore.ErrConflict):
		return refuse(409, reasonConflict, "Idempotency conflict detected.")
	case errors.Is(err, taskintegrationsstore.ErrStale):
		return refuse(409, reasonStale, "Stale snapshot state detected.")
	case errors.Is(err, taskintegrationsstore.ErrInvalidWindow):
		return refuse(422, reasonInvalid, "Snapshot validation failed.")
	case errors.Is(err, taskintegrationsstore.ErrIntervention):
		return refuse(404, reasonMissing, "Intervention not found")
	case errors.Is(err, taskintegrationsstore.ErrChain):
		return refuse(404, reasonMissing, "Attribution chain not found")
	case errors.Is(err, taskintegrationsstore.ErrEvaluation):
		return refuse(404, reasonMissing, "Evaluation not found")
	case errors.Is(err, taskintegrationsstore.ErrHidden):
		return refuse(404, reasonMissing, "Not found")
	case errors.Is(err, taskintegrationsstore.ErrDeviceMissing):
		return refuse(422, reasonDevice, "X-App-Platform and X-Device-Id-Hash are required for device-scoped state")
	case errors.Is(err, taskintegrationsstore.ErrDeviceMismatch):
		return refuse(403, reasonDevice, "Device scope mismatch")
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return apix.ErrAccountErased
	case errors.Is(err, taskintegrationsstore.ErrPeerUnavailable):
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
