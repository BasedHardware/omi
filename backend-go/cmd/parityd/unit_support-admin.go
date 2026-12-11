package main

import (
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
