// Package searchtools serves the global search tiles.
package searchtools

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reader counts tiles independently for an authenticated owner.
type Reader interface {
	Overview(context.Context, apix.Call) (map[string]any, error)
}

// Unit declares only the read-only overview. Loading it must not initialize folders.
func Unit(r Reader) apix.Unit {
	p := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	return apix.Unit{Name: "searchtools", Reasons: []apix.Reason{"overview_unavailable"}, Routes: []apix.Route{{
		Method: "GET", Pattern: "/v1/search/overview", Policy: p,
		Handle: apix.NoInputJSON(func(ctx context.Context, c apix.Call) (map[string]any, error) { return r.Overview(ctx, c) }),
	}}}
}
