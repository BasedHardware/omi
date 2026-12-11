package main

import (
	"context"
	"errors"
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// MountSupportAdminDraft composes the owned routes with a dependency-complete
// parity fixture. The Captain owns registration and fixture provisioning.
func MountSupportAdminDraft(k *Kit, cfg supportadmin.Config, ports supportadmin.Ports, identity *supportadminstore.Identity, deps apitest.Deps) Mount {
	cfg.AdminConfigured = identity.AdminConfigured()
	ports.Identity = identity
	ports.Clock = k.Clock
	deps.Auth = identity.Authenticators()
	mount := k.Serve(supportadmin.Unit(cfg, ports), deps)
	handler := mount.Handler
	mount.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handler.ServeHTTP(w, r.WithContext(identity.Bind(r.Context())))
	})
	return mount
}

func mountSupportAdmin(k *Kit) (Mount, error) {
	ports, err := supportadminstore.StagingPorts(k.Docs, k.Redis, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	roles, err := supportadminstore.New(k.Docs, nil)
	if err != nil {
		return Mount{}, err
	}
	const key = "fixture-support-admin-key"
	identity, err := supportadminstore.NewIdentity(key, "fixture", syntheticSupportTokens{}, roles, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	return MountSupportAdminDraft(k, supportadmin.Config{}, ports, identity,
		apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}), nil
}

type syntheticSupportTokens struct{}

func (syntheticSupportTokens) VerifySupportToken(_ context.Context, value string) (string, error) {
	if value != "fixture-support-token" {
		return "", errors.New("invalid synthetic support token")
	}
	return "uid-test-operator", nil
}

func (s syntheticSupportTokens) VerifyUnrevokedAdminToken(ctx context.Context, value string) (string, error) {
	return s.VerifySupportToken(ctx, value)
}
