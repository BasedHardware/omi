package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/twilio"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
		Entitlements: phoneFixturePlans{docs: k.Docs, clock: k.Clock},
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

// phoneFixturePlans handles the explicit subscription seeds in the phone-calls corpus.
type phoneFixturePlans struct {
	docs  *docstore.Store
	clock clock.Clock
}

func (p phoneFixturePlans) Plan(ctx context.Context, call apix.Call) (rules.Plan, error) {
	ref, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return rules.Plan{}, err
	}
	var seed struct {
		Subscription struct {
			Plan   string `firestore:"plan"`
			Status string `firestore:"status"`
			End    int64  `firestore:"current_period_end"`
		} `firestore:"subscription"`
	}
	err = p.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &seed)
		return readErr
	})
	if err != nil {
		return rules.Plan{}, err
	}
	sub := seed.Subscription
	if sub.Plan == "unlimited" && sub.Status == "active" && sub.End > p.clock.Now().Unix() {
		return rules.Plan{Profile: rules.ProfilePaid}, nil
	}
	return rules.Plan{Profile: rules.ProfileFree, Defaults: rules.Limits{
		MonthlyCalls: new(int64(0)), MaxDurationSeconds: new(int64(300)),
	}}, nil
}
