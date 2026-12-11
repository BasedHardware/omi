package main

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apiratelimit"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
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
	ports, err := supportadminstore.ParityPorts(k.Docs, k.Redis, k.Clock, k.IDs.UUID)
	if err != nil {
		return Mount{}, err
	}
	roles, err := supportadminstore.New(k.Docs, nil)
	if err != nil {
		return Mount{}, err
	}
	identity, err := supportadminstore.NewIdentity(TestAdminKey, "fixture", syntheticSupportTokens{}, roles, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	gate, err := apigate.New(k.Docs, 2*time.Second)
	if err != nil {
		return Mount{}, err
	}
	var limiter apix.Limiter = apitest.Unlimited{}
	if k.Redis != nil {
		ports.Diagnostics, err = supportadminstore.NewDiagnostics(syntheticSupportObjects{k.Redis})
		if err != nil {
			return Mount{}, err
		}
		limiter, err = apiratelimit.New(k.Redis, apiratelimit.Config{Boost: 1})
		if err != nil {
			return Mount{}, err
		}
	}
	cfg := supportadmin.Config{
		DecayEnabled: true, QuietPeriod: 7 * 24 * time.Hour,
		DailyMS: 7_200_000, ThreeDayMS: 28_800_000, WeeklyMS: 36_000_000, DGBudgetMS: 1_800_000,
	}
	return MountSupportAdminDraft(k, cfg, ports, identity,
		apitest.Deps{Gate: gate, Limiter: limiter}), nil
}

type syntheticSupportTokens struct{}

func (syntheticSupportTokens) VerifySupportToken(_ context.Context, value string) (string, error) {
	if value != "fixture-verified-support-token" {
		return "", errors.New("invalid synthetic support token")
	}
	return "uid-test-operator", nil
}

func (syntheticSupportTokens) VerifyUnrevokedAdminToken(_ context.Context, value string) (string, error) {
	if value == "fixture-admin-assertion" {
		return "uid-test-operator", nil
	}
	return "", errors.New("invalid synthetic admin assertion")
}

// The Python recorder seeds these private-bucket objects through given.objects.
// parityd seeds the same synthetic contents into its isolated Redis instance.
type syntheticSupportObjects struct{ redis *redisx.Client }

func (s syntheticSupportObjects) Open(ctx context.Context, _ apix.Call, path string) (io.ReadCloser, error) {
	value, found, err := s.redis.Get(ctx, "fixture:support-admin:object:"+path)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, supportadmin.ErrNotFound
	}
	return io.NopCloser(strings.NewReader(value)), nil
}
