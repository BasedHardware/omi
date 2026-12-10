# Request: the two registration files

To: `gp-00-captain`, `wave0-cloud-harness`. From: `gp-20-phonecalls`.

State when this was written (2026-12-10): this branch has merged
`origin/go-port/integration` at `d65a463fd8c`. `cmd/apid` exists there with its `builder`;
`cmd/parityd`, `tools/parity` and `docs/port-lane.md` do not. The unit is complete against the
shell's types: `phonecalls.Unit(Ports) apix.Unit`, six routes made with `apix.Typed`, a full
`apix.Policy` on each, `*apix.Error` for every refusal, `apix.Call` in every port method.

Neither owned registration file is committed:

- `cmd/apid/mount_phonecalls.go`: `units_gen.go` is generated from the mount files and only
  the integration lane commits it, so a mount file added here leaves the list stale and
  `mountPhonecalls` unreferenced on this branch.
- `cmd/parityd/unit_phone-calls.go`: there is no `cmd/parityd`.

## `cmd/apid/mount_phonecalls.go`

This text was compiled and vetted against `cmd/apid` at `d65a463fd8c` through
`go build -overlay`, without adding it to the tree.

```go
package main

import (
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/twilio"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// twimlPath is the unit's TwiML route, the path Twilio signs after BASE_API_URL.
const twimlPath = "/v1/phone/twiml"

// mountPhonecalls builds the phone-calls unit. Every key is required: a missing one fails
// the mount, never a request.
func mountPhonecalls(b *builder) (apix.Unit, error) {
	keys := []string{"TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_API_KEY_SID",
		"TWILIO_API_KEY_SECRET", "TWILIO_TWIML_APP_SID", "BASE_API_URL", "ENCRYPTION_SECRET"}
	values := make(map[string]string, len(keys))
	var missing []string
	for _, key := range keys {
		value, ok := b.Env(key)
		if !ok || value == "" {
			missing = append(missing, key)
		}
		values[key] = value
	}
	if len(missing) > 0 {
		return apix.Unit{}, errors.New("phone-calls: missing " + strings.Join(missing, ", "))
	}
	if err := crypt.Check(values["ENCRYPTION_SECRET"]); err != nil {
		return apix.Unit{}, fmt.Errorf("phone-calls: ENCRYPTION_SECRET: %w", err)
	}
	provider, err := twilio.New(twilio.Config{
		BaseURL:    twilio.DefaultBaseURL,
		AccountSID: values["TWILIO_ACCOUNT_SID"], AuthToken: values["TWILIO_AUTH_TOKEN"],
		APIKeySID: values["TWILIO_API_KEY_SID"], APIKeySecret: values["TWILIO_API_KEY_SECRET"],
		TwiMLAppSID: values["TWILIO_TWIML_APP_SID"],
		WebhookURL:  strings.TrimRight(values["BASE_API_URL"], "/") + twimlPath,
		Timeout:     10 * time.Second,
	}, twilioTransport())
	if err != nil {
		return apix.Unit{}, fmt.Errorf("phone-calls: %w", err)
	}
	store := phonecallstore.New(b.Docs, crypt.New(values["ENCRYPTION_SECRET"]), phonecallstore.UUID4)
	return phonecalls.Unit(phonecalls.Ports{
		Numbers: store, Claims: store, Overrides: store,
		Provider: provider, Signer: provider,
		Usage:        phonecallstore.NewUsage(b.Redis),
		Entitlements: phonecallstore.UnportedPlans{},
		Clock:        b.Clock,
	}), nil
}

// twilioTransport connects only to public addresses; the adapter's client follows no
// redirect and bounds every response.
func twilioTransport() http.RoundTripper {
	return &http.Transport{
		DialContext:           safehttp.PublicDial(&net.Resolver{}, &net.Dialer{Timeout: 5 * time.Second}),
		TLSHandshakeTimeout:   5 * time.Second,
		ResponseHeaderTimeout: 10 * time.Second,
		MaxIdleConnsPerHost:   4,
		IdleConnTimeout:       90 * time.Second,
		ForceAttemptHTTP2:     true,
	}
}
```

The seven keys are the ones the Python process reads for these routes
(`utils/twilio_service.py:34-38`, `routers/phone_calls.py:271`, `utils/encryption.py`). None is
new, and no value is read anywhere but through `b.Env`.

Two things keep this mount from serving, both stated in `DESIGN.md`:

1. `Entitlements` is `phonecallstore.UnportedPlans{}`: every user route answers 500, reason
   `plans_unported`, until `requests/entitlements-port.md` lands.
2. The TwiML route's verifier needs the request body
   (`requests/apix-signed-body-and-raw-output.md`).

## `cmd/parityd/unit_phone-calls.go`

Registers the same `phonecalls.Unit`, with the harness's parts in place of the production
ones:

| Port | In `parityd` |
| --- | --- |
| `Numbers`, `Claims`, `Overrides` | `phonecallstore.New(docs, crypt.New(<test secret>), <seeded id source>)`. `New` takes the id source so a created record's id is reproducible |
| `Usage` | `phonecallstore.NewUsage(redis)` |
| `Provider`, `Signer` | `twilio.New(cfg, <stub transport>)` with `cfg.BaseURL` the loopback provider stub (`twilio.New` takes any `http` or `https` origin; reaching only public addresses is the production transport's job) |
| `Entitlements` | the billing unit's adapter. Until it exists the harness needs a stand-in that reads `users/{uid}.subscription`; a lane cannot write that stand-in without copying the subscription rules, which is why it is not here |
| `Clock` | the harness clock |

The corpus was written for these test values, on both sides (Python reads the same names from
its environment):

| Key | Value |
| --- | --- |
| `TWILIO_ACCOUNT_SID` | `ACtest00000000000000000000000000` |
| `TWILIO_AUTH_TOKEN` | `test-auth-token-0000000000000000` |
| `TWILIO_API_KEY_SID` | `SKtest00000000000000000000000000` |
| `TWILIO_API_KEY_SECRET` | `test-api-key-secret-000000000000` |
| `TWILIO_TWIML_APP_SID` | `APtest00000000000000000000000000` |
| `BASE_API_URL` | `https://api.example.test` |
| `ENCRYPTION_SECRET` | `omi_test_secret_0123456789abcdef0123456789` |

Every `x-twilio-signature` in the corpus is the HMAC-SHA1 of
`https://api.example.test/v1/phone/twiml` and the case's form under that auth token. They are
test values made up for this corpus; none is a credential of any account.
