package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// StageMCPREST constructs the unregistered unit and its key authenticator.
// The caller supplies the pending global key store and request-local key binding.
func StageMCPREST(cfg mcpkeys.Config, deps mcprest.Deps) (apix.Unit, *mcpkeys.Authenticator, error) {
	keys := mcpkeys.New(cfg)
	deps.KeyUse = keys
	unit, err := mcprest.Unit(deps)
	return unit, keys, err
}
