package pipelinehttp

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Identities supplies the deployment's independent service identity pairs.
type Identities struct {
	Worker, Sync, Finalization, Enrichment apix.OIDCConfig
	RecoveryAudience, ProviderAudience     string
	ProviderHandler, EnrichmentHandler     string
}

// NewOIDC builds the route allowlist with the same audience and invoker fallbacks as Python.
// Empty configuration never authorizes traffic. Validation is supplied by the caller.
func NewOIDC(cfg Identities, validate apix.TokenValidator) (OIDC, error) {
	fallback := func(value, other string) string {
		if s := strings.TrimSpace(value); s != "" {
			return s
		}
		return strings.TrimSpace(other)
	}
	cfg.Enrichment.Invoker = fallback(cfg.Enrichment.Invoker, cfg.Sync.Invoker)
	cfg.Enrichment.Audience = fallback(cfg.Enrichment.Audience, cfg.EnrichmentHandler)
	roles := map[string]apix.OIDCConfig{
		"worker": cfg.Worker, "sync": cfg.Sync, "finalization": cfg.Finalization, "enrichment": cfg.Enrichment,
		"shadow":   {Audience: cfg.RecoveryAudience, Invoker: cfg.Worker.Invoker},
		"recovery": {Audience: cfg.RecoveryAudience, Invoker: cfg.Sync.Invoker},
		"provider": {Audience: fallback(cfg.ProviderAudience, cfg.ProviderHandler), Invoker: cfg.Sync.Invoker},
	}
	verified := OIDC{}
	for name, role := range roles {
		role.Audience = strings.TrimSpace(role.Audience)
		role.Invoker = strings.TrimSpace(role.Invoker)
		if role.Audience == "" || role.Invoker == "" {
			continue
		}
		verifier, err := apix.NewInternalOIDC(role, validate)
		if err != nil {
			return nil, err
		}
		verified[name] = verifier
	}
	return verified, nil
}
