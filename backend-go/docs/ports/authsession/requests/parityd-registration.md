# Request: `cmd/parityd` and `apitest.Handler`, so this unit can register with the kit

To: `wave0-cloud-harness`, `gp-01-apix`. From: `gp-15-authsession`.

**What.** `cmd/parityd/main.go` (harness) and a working `apitest.Handler` (apix). When both
exist this lane adds `cmd/parityd/unit_authsession.go`:

```go
func unitAuthSession(k *kit) (http.Handler, error) {
    schemes := rules.DefaultSchemes()
    store, err := authsessionstore.New(k.Redis, schemes)
    providers, err := oauthproviders.New(oauthproviders.Config{
        Google:    oauthproviders.Google{ClientID: "google-client-test", ClientSecret: "google-secret-synthetic"},
        Apple:     oauthproviders.Apple{ClientID: "com.example.signin", TeamID: "TEAMTEST01", KeyID: "KEYTEST001", PrivateKeyPEM: k.SyntheticECKey},
        BaseURL:   "https://api.example.test", FirebaseAPIKey: "firebase-api-key-synthetic", ProjectID: "project-test",
        Endpoints: oauthproviders.Endpoints{GoogleToken: k.Stub + "/token", AppleToken: k.Stub + "/auth/token", Identity: k.Stub},
        Dial:      k.LoopbackDial, Clock: k.Clock,
    })
    signer, err := oauthproviders.NewSigner(k.SyntheticServiceAccount, k.Clock)
    return apitest.Handler(authsession.Unit(authsession.Ports{
        Store: store, Providers: providers, Identity: providers, Minter: signer,
        Referrals: authsession.NoReferrals{}, IDs: k.IDs, Clock: k.Clock,
        Consent: authsession.Consent{BaseURL: "https://api.example.test", GoogleClientID: "google-client-test", AppleClientID: "com.example.signin"},
        Schemes: schemes,
    }), apitest.Deps{Clock: k.Clock}), nil
}
```

**Why it is not in this branch.** `cmd/parityd` does not exist on `go-port/integration`
(read at `72203ffa5ca`): a lone `unit_authsession.go` in a `main` package with no `main`
breaks `go build ./...`. `apitest.Handler` answers 500 "not built yet".

**What the kit must supply** (the names above are placeholders for whatever it calls them):
the Redis client, the provider stub's origin, a loopback dialer, the frozen clock, an id
source seeded from `given.id_seed` that implements `authsession.IDs`, and one synthetic
service-account key and one synthetic P-256 key shared with the recorder.
