// Package authfences checks BYOK enrolment during API request admission.
package authfences

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"unicode/utf8"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

var _ apix.Fence = (*BYOK)(nil)

// BYOK verifies that supplied provider keys match the tenant's enrolment.
type BYOK struct {
	cache  *stateCache
	clock  clock.Clock
	pepper string
}

// NewBYOK builds the fence and registers its metrics with the server's registry.
func NewBYOK(store StateStore, pepper string, c clock.Clock, reg prometheus.Registerer) (*BYOK, error) {
	if store == nil || c == nil || reg == nil {
		return nil, errors.New("byok: state store, clock and metric registerer are required")
	}
	if !utf8.ValidString(pepper) {
		return nil, errors.New("byok: fingerprint pepper must be valid UTF-8")
	}
	cache, err := newStateCache(store, c, reg)
	if err != nil {
		return nil, fmt.Errorf("byok: register state cache metrics: %w", err)
	}
	return &BYOK{cache: cache, clock: c, pepper: pepper}, nil
}

// Fences builds the fences for apid from its tenant-root reader.
func Fences(pepper string, root TenantRootReader, c clock.Clock, reg prometheus.Registerer) ([]apix.Fence, error) {
	if root == nil {
		return nil, errors.New("byok: tenant root reader is required")
	}
	fence, err := NewBYOK(tenantStateStore{root: root}, pepper, c, reg)
	if err != nil {
		return nil, err
	}
	return []apix.Fence{fence}, nil
}

// Name identifies this fence in mount errors and observations.
func (*BYOK) Name() string { return "byok" }

// For binds the route's recovery policy and checks only Firebase and admin-on-behalf callers.
func (b *BYOK) For(_, pattern string, p apix.Policy) (apix.Admit, error) {
	paths := recoveryPaths()
	recovery := slices.Contains(paths[:], pattern)
	mode := rules.Validate
	switch p.BYOK {
	case apix.BYOKValidate:
		if recovery {
			return nil, errors.New("recovery path requires BYOKRecovery")
		}
	case apix.BYOKRecovery:
		if !recovery {
			return nil, errors.New("BYOKRecovery requires a recovery path")
		}
		mode = rules.Recovery
	default:
		return nil, errors.New("unknown BYOK mode")
	}
	var admit apix.Admit
	if slices.ContainsFunc(p.Auth, byokClass) {
		admit = func(ctx context.Context, principal apix.Principal, in apix.Input) (apix.Principal, *apix.Error) {
			return b.admit(ctx, principal, in, mode)
		}
	}
	return admit, nil
}

func recoveryPaths() [5]string {
	return [...]string{"/v1/payments/available-plans", "/v1/users/budget-choice", "/v1/payments/overage-info",
		"/v1/users/me/byok-active", "/v1/users/me/subscription"}
}

func providerNames() [5]string {
	return [...]string{"openai", "anthropic", "gemini", "openrouter", "deepgram"}
}

func providerHeader(provider string) string { return "X-BYOK-" + provider }

func byokClass(class apix.AuthClass) bool {
	return class == apix.AuthFirebaseUser || class == apix.AuthAdminKeyUID
}

func (b *BYOK) admit(ctx context.Context, p apix.Principal, in apix.Input, mode rules.Mode) (apix.Principal, *apix.Error) {
	if !byokClass(p.Class) {
		return p, nil
	}
	p.Keys = nil
	var present []string
	keys := make(map[string]string)
	for _, provider := range providerNames() {
		if key := in.Header(providerHeader(provider)); key != "" {
			present = append(present, provider)
			keys[provider] = key
		}
	}
	if len(present) == 0 {
		return p, nil
	}

	state := b.cache.load(ctx, tenantID(p.Tenant))
	result := rules.Decide(rules.Input{
		Present: present, Mode: mode, State: state, Now: b.clock.Now(),
		Verify: func(provider string, storedFP rules.Fingerprint) bool {
			return fingerprintMatches(keys[provider], storedFP, b.pepper)
		},
	})
	p.Keys = result.Keys
	switch result.Refuse {
	case rules.None:
		return p, nil
	case rules.Missing:
		return p, &apix.Error{Status: http.StatusForbidden, Reason: apix.ReasonBYOKKeyMissing,
			Detail: "BYOK key header missing for enrolled provider: " + result.Provider}
	case rules.Mismatch:
		return p, &apix.Error{Status: http.StatusForbidden, Reason: apix.ReasonBYOKKeyMismatch,
			Detail: "BYOK key fingerprint mismatch for provider: " + result.Provider}
	}
	return p, &apix.Error{Status: http.StatusInternalServerError, Reason: apix.ReasonUnknown}
}

// Invalidate drops a tenant's cached enrolment after an enrolment write.
func (b *BYOK) Invalidate(uid string) { b.cache.invalidate(tenantID(uid)) }
