package main

import (
	"net"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/oauthproviders"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/tools/parity/kit"
)

type authSessionIDs struct{ ids *kit.IDs }

func (s authSessionIDs) New() (string, error) { return s.ids.UUID(), nil }

func mountAuthSession(k *Kit) (Mount, error) {
	schemes := rules.DefaultSchemes()
	store, err := authsessionstore.New(k.Redis, schemes)
	if err != nil {
		return Mount{}, err
	}
	const base = "https://api.example.test"
	dialer := &net.Dialer{Timeout: time.Second}
	providers, err := oauthproviders.New(oauthproviders.Config{
		Google:  oauthproviders.Google{ClientID: "test-google-client", ClientSecret: "test-google-secret"},
		BaseURL: base, FirebaseAPIKey: "test-firebase-key", Clock: k.Clock, Dial: dialer.DialContext,
		Endpoints: oauthproviders.Endpoints{
			GoogleToken: authSessionStub(k, "oauth.google.token") + "/token",
			AppleToken:  authSessionStub(k, "oauth.apple.token") + "/auth/token",
			Identity:    authSessionStub(k, "firebase.signin"),
		},
	})
	if err != nil {
		return Mount{}, err
	}
	unit := authsession.Unit(authsession.Ports{
		Store: store, Providers: providers, Identity: providers,
		Minter: oauthproviders.NoSigner{}, Referrals: authsession.NoReferrals{}, IDs: authSessionIDs{k.IDs},
		Clock: k.Clock, Consent: authsession.Consent{BaseURL: base, GoogleClientID: "test-google-client"}, Schemes: schemes,
	})
	return k.Serve(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}), nil
}

func authSessionStub(k *Kit, provider string) string {
	if url := k.Providers[provider]; url != "" {
		return url
	}
	return "http://127.0.0.1:1"
}
