package appscatalog

import (
	"context"
	"crypto/sha256"
	"encoding/base64"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Registration contains the public fields needed to renew an existing authorization.
type Registration struct {
	Server, Client, Redirect string
}

// Discovery describes the authorization server found for the registration.
type Discovery struct {
	Endpoint string
	Scopes   []string
}

// AuthorizationStore rotates a pending verifier without replacing issued tokens.
type AuthorizationStore interface {
	Registration(context.Context, apix.Call, string) (Registration, error)
	SaveChallenge(context.Context, apix.Call, string, string, string) error
}

// Metadata resolves the public provider and formats its consent URL.
type Metadata interface {
	Discover(context.Context, apix.Call, string) Discovery
	Consent(Registration, Discovery, string, string) string
}

// ReauthorizeUnit accepts only existing registrations.
func ReauthorizeUnit(store AuthorizationStore, provider Metadata, random func([]byte) (int, error)) apix.Unit {
	p := policy(true, apix.EffectMutation)
	p.AuthActivity = apix.AuthWithActivityHooks
	p.DataDomain = apix.DomainCredentials
	handler := func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		id := in.Path("app_id")
		reg, err := store.Registration(ctx, call, id)
		if err != nil {
			return apix.Output{}, managedError(err)
		}
		if reg.Server == "" || reg.Client == "" || reg.Redirect == "" {
			return apix.Output{}, refusal(422, apix.ReasonInvalidRequest, "App is not an OAuth MCP server app")
		}
		meta := provider.Discover(ctx, call, reg.Server)
		if meta.Endpoint == "" {
			return apix.Output{}, refusal(502, ReasonCacheUnavailable, "MCP server authorization is unavailable")
		}
		var bytes [96]byte
		if n, randomErr := random(bytes[:]); randomErr != nil || n != len(bytes) {
			return apix.Output{}, internalRefusal(ReasonCacheUnavailable)
		}
		state := base64.RawURLEncoding.EncodeToString(bytes[:32])
		verifier := base64.RawURLEncoding.EncodeToString(bytes[32:])
		if err = store.SaveChallenge(ctx, call, id, state, verifier); err != nil {
			return apix.Output{}, refused(err)
		}
		sum := sha256.Sum256([]byte(verifier))
		target := provider.Consent(reg, meta, state, base64.RawURLEncoding.EncodeToString(sum[:]))
		return apix.Output{Body: map[string]string{"auth_url": target}}, nil
	}
	return apix.Unit{Name: "app-reauthorize", Reasons: Reasons(), Routes: []apix.Route{{Method: "POST", Pattern: "/v1/apps/{app_id}/mcp/authorize", Policy: p, Handle: handler}}}
}
