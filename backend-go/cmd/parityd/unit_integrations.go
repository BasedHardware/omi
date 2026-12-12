package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/staging"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// MountIntegrations builds the Slice 1a parity unit with the owner-projection fixtures.
func (k *Kit) MountIntegrations(plans integrationsstore.Plans, channels integrationsstore.ChannelConfig, views integrationsstore.Views) (Mount, error) {
	store, err := integrationsstore.New(k.Docs, k.Redis)
	if err != nil {
		return Mount{}, err
	}
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = store
	return k.Serve(integrationapi.Unit(integrationsstore.Bind(store, plans, channels, views)), apitest.Deps{
		Gate: gate, Limiter: apitest.Unlimited{}, Auth: auth,
	}), nil
}

func mountIntegrations(k *Kit) (Mount, error) {
	plans, views := staging.IntegrationPorts(k.Docs, k.Redis, k.Clock, "test-encryption-secret-for-e2e-testing-32chars!")
	return k.MountIntegrations(plans, integrationsstore.ChannelConfig{}, views)
}
