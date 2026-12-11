package main

import (
	"errors"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/twilio"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func mountPhoneCalls(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	provider, err := parityTwilio(k.Providers)
	if err != nil {
		return Mount{}, err
	}
	codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	store := phonecallstore.New(k.Docs, codec, func() (string, error) { return k.IDs.UUID(), nil })
	unit := phonecalls.Unit(phonecalls.Ports{
		Numbers: store, Claims: store, Overrides: store, Usage: phonecallstore.NewUsage(k.Redis),
		Provider: provider, Signer: provider, Clock: k.Clock,
		Entitlements: entitlementstore.NewPlans(k.Docs, k.Clock, entitlementstore.PlanConfig{}),
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}

func parityTwilio(providers map[string]string) (*twilio.Client, error) {
	// A run with only local cases may have no Twilio stub lanes.
	base := "http://127.0.0.1:1"
	for _, lane := range []string{"twilio.caller-id.read", "twilio.caller-id.validate", "twilio.caller-id.delete"} {
		if origin := providers[lane]; origin != "" {
			base = origin
			break
		}
	}
	u, err := url.Parse(base)
	if err != nil || u.Scheme != "http" || !net.ParseIP(u.Hostname()).IsLoopback() {
		return nil, errors.New("phone-calls parity requires a loopback Twilio stub")
	}
	return twilio.New(twilio.Config{
		BaseURL: base, AccountSID: "ACtest00000000000000000000000000",
		AuthToken: "test-auth-token-" + strings.Repeat("0", 16), APIKeySID: "SKtest00000000000000000000000000",
		APIKeySecret: "test-api-key-secret-" + strings.Repeat("0", 12), TwiMLAppSID: "APtest00000000000000000000000000",
		WebhookURL: "https://api.example.test/v1/phone/twiml", Timeout: time.Second,
	}, &http.Transport{DisableKeepAlives: true})
}
