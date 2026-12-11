package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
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
	return k.Serve(integrationsstore.Unit(store, plans, channels, views), apitest.Deps{
		Gate: gate, Limiter: apitest.Unlimited{}, Auth: auth,
	}), nil
}
