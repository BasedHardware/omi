package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) xAccount() (apix.Unit, error) {
	s := integrationstailstore.Store{Docs: b.docs, Redis: b.redis}
	if b.docs != nil && os.Getenv("X_OAUTH_CLIENT_SECRET") != "" {
		s.ClientID = os.Getenv("X_OAUTH_CLIENT_ID")
		s.Callback = os.Getenv("X_OAUTH_REDIRECT_URI")
		s.Scopes = optionalEnv("X_OAUTH_SCOPES")
	}
	return integrationstail.XAccount(s, clock.System{}), nil
}
