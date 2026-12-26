// Package devtail serves Firebase-authenticated key issuance and revocation.
package devtail

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Store binds the key families to their scope registries and fenced writes.
type Store interface {
	Scopes(mcp bool) (allowed, defaults []string)
	Issue(ctx context.Context, c apix.Call, mcp bool, name string, scopes []string, explicit bool) (map[string]any, error)
	Revoke(ctx context.Context, c apix.Call, mcp bool, id string) error
}

// Fence checks the cutover and directory policy before a key change.
type Fence func(context.Context, apix.Call, apix.Input) *apix.Error

// Unit requires a Firebase user even when admin authentication is configured.
func Unit(store Store, fence Fence) apix.Unit {
	routes := []apix.Route{}
	for _, mcp := range []bool{false, true} {
		path, surface := "/v1/dev/keys", apix.SurfaceDeveloperAPI
		if mcp {
			path, surface = "/v1/mcp/keys", apix.SurfaceMCP
		}
		policy := apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced, Effect: apix.EffectMutation, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), Surface: surface, DataDomain: apix.DomainCredentials, MaxBodyBytes: 1 << 20}
		routes = append(routes, apix.Route{Method: "POST", Pattern: path, Policy: policy, Handle: handler(store, fence, mcp, true)})
		policy.MaxBodyBytes = apix.BodyNone
		routes = append(routes, apix.Route{Method: "DELETE", Pattern: path + "/{key_id}", Policy: policy, Handle: handler(store, fence, mcp, false)})
	}
	return apix.Unit{Name: "developer-write", Reasons: []apix.Reason{"developer_refused", "developer_read_unavailable"}, Routes: routes}
}

func handler(s Store, fence Fence, mcp, create bool) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil }, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if denied := fence(ctx, c, in); denied != nil {
			return apix.Output{}, denied
		}
		if !create {
			return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}, s.Revoke(ctx, c, mcp, in.Path("key_id"))
		}
		allowed, defaults := s.Scopes(mcp)
		key, bad := decode(in.Body, allowed, defaults, mcp)
		if bad != nil {
			return apix.Output{}, bad
		}
		body, err := s.Issue(ctx, c, mcp, key.name, key.scopes, key.explicit)
		return apix.Output{Body: body}, err
	}, func(out apix.Output) apix.Output { return out })
}

// Refuse labels an expected key management error.
func Refuse(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: "developer_refused", Detail: detail}
}
