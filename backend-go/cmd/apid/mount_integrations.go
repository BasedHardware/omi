package main

import (
	"github.com/BasedHardware/omi/backend-go/cmd/internal/staging"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountIntegrations(b *builder) (apix.Unit, error) {
	secret, _ := b.Env("ENCRYPTION_SECRET")
	var store *integrationsstore.Store
	if b.Docs != nil {
		var err error
		store, err = integrationsstore.New(b.Docs, b.Redis)
		if err != nil {
			return apix.Unit{}, err
		}
	}
	plans, views := staging.IntegrationPorts(b.Docs, b.Redis, b.Clock, secret)
	return integrationapi.Unit(integrationsstore.Bind(store, plans, integrationsstore.ChannelConfig{}, views)), nil
}
