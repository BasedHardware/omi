package userstail

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AccountReadsPorts serve the owner's account reads. Each port only reads.
type AccountReadsPorts struct {
	Control ControlReader
}

// AccountReadsDeclaration lists the account-reads routes and policies with no ports.
func AccountReadsDeclaration() apix.Unit { return accountReads(AccountReadsPorts{}) }

// AccountReadsUnit mounts the account reads the read-only wave serves. Python's build
// floors are all zero, so no floor reaches this unit.
func AccountReadsUnit(p AccountReadsPorts) (apix.Unit, error) {
	if p.Control == nil {
		return apix.Unit{}, errors.New("userstail: account reads need every port")
	}
	return accountReads(p), nil
}

func accountReads(p AccountReadsPorts) apix.Unit {
	control := func(ctx context.Context, c call, in input) (output, error) {
		return cutover(ctx, c, in, p.Control, nil)
	}
	// The tail's own policies, so the subset cannot drift from the full unit. Each of
	// these patterns is a single GET route in the tail.
	tail := unit(Ports{}, audioRoutes{})
	shared := func(pattern string, fn apix.HandlerFunc) apix.Route {
		r := tail.Routes[slices.IndexFunc(tail.Routes, func(r apix.Route) bool { return r.Pattern == pattern })]
		r.Handle = fn
		return r
	}
	return apix.Unit{Name: "account-reads", Reasons: tail.Reasons, Routes: []apix.Route{
		shared("/v1/account/cutover/control", control),
	}}
}
