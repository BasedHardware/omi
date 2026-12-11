package main

import (
	"net"
	"net/http"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/twilio"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

func mountPhonecalls(b *builder) (apix.Unit, error) {
	account, _ := b.Env("TWILIO_ACCOUNT_SID")
	token, _ := b.Env("TWILIO_AUTH_TOKEN")
	keyID, _ := b.Env("TWILIO_API_KEY_SID")
	keySecret, _ := b.Env("TWILIO_API_KEY_SECRET")
	app, _ := b.Env("TWILIO_TWIML_APP_SID")
	webhook, _ := b.Env("APID_TWILIO_WEBHOOK_URL")
	secret, _ := b.Env("ENCRYPTION_SECRET")
	plans := b.phonePlans()
	if b.Docs == nil {
		return phonecalls.Unit(phonecalls.Ports{Entitlements: plans}), nil
	}
	if err := crypt.Check(secret); err != nil {
		return apix.Unit{}, err
	}
	const timeout = 5 * time.Second
	provider, err := twilio.New(twilio.Config{
		BaseURL: twilio.DefaultBaseURL, AccountSID: account, AuthToken: token,
		APIKeySID: keyID, APIKeySecret: keySecret, TwiMLAppSID: app, WebhookURL: webhook, Timeout: timeout,
	}, &http.Transport{
		DialContext:       safehttp.PublicDial(net.DefaultResolver, &net.Dialer{Timeout: timeout}),
		DisableKeepAlives: true,
	})
	if err != nil {
		return apix.Unit{}, err
	}
	store := phonecallstore.New(b.Docs, crypt.New(secret), func() (string, error) {
		id, err := uuid.NewRandom()
		return id.String(), err
	})
	return phonecalls.Unit(phonecalls.Ports{
		Numbers: store, Claims: store, Overrides: store, Usage: phonecallstore.NewUsage(b.Redis),
		Provider: provider, Signer: provider, Entitlements: plans, Clock: b.Clock,
	}), nil
}
