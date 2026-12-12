// Package desktop serves the desktop backend's public Slice 1a routes.
package desktop

import (
	"context"
	"errors"
	"fmt"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Config contains boot-time release provenance. Nil means an optional variable
// was absent; a non-nil empty value still appears on the wire.
type Config struct {
	ReleaseTag            *string
	ReleaseSHA            *string
	ReleaseChannel        *string
	BackendReleaseSHA     *string
	BackendReleaseChannel *string
	FallbackBackendSHA    string
}

const (
	reasonRedisNotReady apix.Reason = "redis_not_ready"
	reasonVMRetired     apix.Reason = "agent_vm_retired"
)

// Reasons lists the non-shell request outcomes.
func Reasons() []apix.Reason { return []apix.Reason{reasonRedisNotReady, reasonVMRetired} }

// New builds the unit after checking credential custody. hasEnv is the binary's
// boot-time presence check, including empty variables. A nil probe means Redis
// is unconfigured. Neither the environment lookup nor the config is retained.
func New(cfg Config, probe RedisReadiness, hasEnv func(string) bool) (apix.Unit, error) {
	if err := checkCredentials(hasEnv); err != nil {
		return apix.Unit{}, err
	}
	u := build(cfg, probe)
	if err := checkPublicRoutes(u.Routes); err != nil {
		return apix.Unit{}, err
	}
	return u, nil
}

// Declaration returns the inventory without consulting process credentials.
func Declaration() apix.Unit {
	u := build(Config{}, nil)
	for i := range u.Routes {
		u.Routes[i].Handle = nil
	}
	return u
}

func build(cfg Config, probe RedisReadiness) apix.Unit {
	h := health(cfg)
	return apix.Unit{
		Name: "desktop",
		Routes: []apix.Route{
			{Method: "GET", Pattern: "/{$}", Policy: public(apix.SurfaceMonitoring, apix.DomainMetrics), Handle: fixed(h)},
			{Method: "GET", Pattern: "/health", Policy: public(apix.SurfaceMonitoring, apix.DomainMetrics), Handle: fixed(h)},
			{Method: "GET", Pattern: "/ready", Policy: public(apix.SurfaceMonitoring, apix.DomainMetrics), Handle: readiness(probe)},
			{Method: "GET", Pattern: "/.well-known/apple-developer-domain-association.txt", Policy: public(apix.SurfaceWellKnown, apix.DomainAuth), Handle: fixed(appleAssociation())},
			{Method: "POST", Pattern: "/v2/agent/provision", Policy: public(apix.SurfaceFirstPartyApp, apix.DomainApps), Handle: fixed(retiredVM())},
			{Method: "POST", Pattern: "/v2/agent/vm/stop-self", Policy: public(apix.SurfaceFirstPartyApp, apix.DomainApps), Handle: fixed(retiredVM())},
			{Method: "GET", Pattern: "/v2/agent/status", Policy: public(apix.SurfaceFirstPartyApp, apix.DomainApps), Handle: fixed(vmStatus())},
		},
		Reasons: Reasons(),
	}
}

func public(surface apix.Surface, domain apix.DataDomain) apix.Policy {
	return apix.Policy{
		Effect: apix.EffectPureRead,
		Auth:   []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: surface, DataDomain: domain,
	}
}

// The retirement contract forbids a 401. Slice 1a has no credentials, optional
// audience, tenant gate or rate subject for the shell to resolve.
func checkPublicRoutes(routes []apix.Route) error {
	for _, route := range routes {
		p := route.Policy
		if !slices.Equal(p.Auth, []apix.AuthClass{apix.AuthNone}) || p.Deletion != apix.GateNone ||
			p.OptionalFirebaseAudience || route.Verify != nil || p.RateLimit != apix.NoRateLimit() {
			return fmt.Errorf("desktop: %s %s requires a public policy without tenant admission", route.Method, route.Pattern)
		}
	}
	return nil
}

func checkCredentials(hasEnv func(string) bool) error {
	if hasEnv == nil {
		return errors.New("desktop: startup requires a credential presence check")
	}
	for _, name := range [...]string{
		"ANTHROPIC_API_KEY", "DESKTOP_ANTHROPIC_API_KEY", "AGENT_ANTHROPIC_API_KEY", "ANTHROPIC_ADMIN_API_KEY",
		"OPENAI_API_KEY", "AZURE_OPENAI_API_KEY",
		"GEMINI_API_KEY", "DESKTOP_GEMINI_API_KEY", "AGENT_GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY",
		"GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_CREDENTIALS", "GOOGLE_CLOUD_ACCESS_TOKEN",
		"VERTEX_API_KEY", "VERTEX_AI_API_KEY", "VERTEX_ACCESS_TOKEN", "AI_STUDIO_API_KEY", "GOOGLE_AI_STUDIO_API_KEY",
	} {
		if hasEnv(name) {
			return fmt.Errorf("desktop: forbidden provider credential variable %s is set", name)
		}
	}
	return nil
}

func noInput(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func output(out apix.Output) apix.Output { return out }

func fixed(out apix.Output) apix.HandlerFunc {
	return apix.Typed(noInput, func(context.Context, apix.Call, struct{}) (apix.Output, error) {
		return out, nil
	}, output)
}
