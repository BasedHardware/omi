package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/staging"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountDeveloper(k *Kit) (Mount, error) {
	unit, err := staging.Developer(k.Docs, k.Redis, k.Clock, "test-encryption-secret-for-e2e-testing-32chars!", "demo-developer-cursor")
	if err != nil {
		return Mount{}, err
	}
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	auth, err := devapistore.NewAuthenticator(k.Docs, devapistore.NewCache(k.Redis), k.Clock, k.Docs.TouchDeveloperCredential)
	if err != nil {
		return Mount{}, err
	}
	authenticators := make(apix.Authenticators)
	authenticators[apix.AuthDevAPIKey] = auth
	return k.Serve(unit, apitest.Deps{
		Gate: gate, Limiter: apitest.Unlimited{}, Auth: authenticators,
	}), nil
}
