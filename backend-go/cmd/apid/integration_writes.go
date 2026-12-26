package main

import (
	"crypto/rand"
	"errors"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) integrationCallback() (apix.Unit, error) {
	states := integrationsstore.States{Docs: b.docs, Redis: b.redis}
	provider := integrationsstore.Google{States: states, Clock: clock.System{}, Base: os.Getenv("BASE_API_URL"), Client: os.Getenv("GOOGLE_CLIENT_ID"), Secret: os.Getenv("GOOGLE_CLIENT_SECRET")}
	return integrations.CallbackUnit(provider, provider.Base != "" && provider.Client != "" && provider.Secret != ""), nil
}

func (b *batch) integrationURL() (apix.Unit, error) {
	return integrations.URLUnit(integrationsstore.States{Docs: b.docs, Redis: b.redis}, clock.System{}, rand.Read, os.Getenv("BASE_API_URL"), os.Getenv("GOOGLE_CLIENT_ID")), nil
}

func (b *batch) integrationWrites() (apix.Unit, error) {
	if b.docs == nil {
		return integrations.Writes(nil, nil), nil
	}
	if !loopback(os.Getenv("FIRESTORE_EMULATOR_HOST"), false) {
		return apix.Unit{}, errors.New("integration-writes requires the loopback Firestore emulator")
	}
	store, err := integrationsstore.New(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	return integrations.Writes(store, clock.System{}), nil
}
