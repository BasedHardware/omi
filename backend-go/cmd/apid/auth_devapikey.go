package main

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type localDeveloperAuth struct {
	developer, integration apix.Authenticator
}

func (a localDeveloperAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if in.Path("app_id") != "" {
		return a.integration.Authenticate(ctx, class, in)
	}
	return a.developer.Authenticate(ctx, class, in)
}

func stagedDeveloperAuth(b *builder) (apix.Authenticator, error) {
	developer, err := devapistore.NewAuthenticator(b.Docs, devapistore.NewCache(b.Redis), b.Clock, b.Docs.TouchDeveloperCredential)
	if err != nil {
		return nil, err
	}
	integration, err := integrationsstore.New(b.Docs, b.Redis)
	if err != nil {
		return nil, err
	}
	return localDeveloperAuth{developer: developer, integration: integration}, nil
}
