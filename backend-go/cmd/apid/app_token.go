package main

import (
	"context"
	"errors"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) appToken() (apix.Unit, error) {
	if b.docs == nil {
		return mcpoauth.AppTokenUnit(nil, nil), nil
	}
	if strings.TrimSpace(os.Getenv("OMI_PLUGIN_TRANSPORT_JSON")) != "" {
		return apix.Unit{}, appscatalog.ErrPluginTransportSet
	}
	client := &http.Client{Timeout: 3 * time.Second, Transport: b.jwks}
	verifier, err := firebaseauth.New(firebaseauth.Config{ProjectID: b.primary.Project, Clock: clock.System{}, HTTPClient: client})
	if err != nil {
		return apix.Unit{}, err
	}
	verify := func(ctx context.Context, token string) (string, error) {
		uid, err := verifier.Verify(ctx, token)
		if errors.Is(err, firebaseauth.ErrKeysUnavailable) {
			return "", mcpoauth.ReadError(401, "Error verifying Firebase ID token. Please re-authenticate.")
		}
		return uid, err
	}
	accounts := appsstore.NewConsent(b.catalogStore(), verify, appsstore.PublicTransport())
	return mcpoauth.AppTokenUnit(accounts, accounts), nil
}
