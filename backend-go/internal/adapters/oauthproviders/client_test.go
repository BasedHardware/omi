package oauthproviders_test

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/oauthproviders"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const apiKey = "firebase-api-key-synthetic"

func fixedClock() clock.Fixed {
	return clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)}
}

// decodePart decodes one base64url part of a compact JWT.
func decodePart(t *testing.T, part string) []byte {
	t.Helper()
	decoded, err := base64.RawURLEncoding.DecodeString(part)
	if err != nil {
		t.Fatalf("a token part is not base64url: %v", err)
	}
	return decoded
}

func live(t *testing.T) (context.Context, apix.Call) {
	t.Helper()
	return t.Context(), apitest.CallForTest(t, "")
}

// seen is one request the stub received.
type seen struct {
	path, query, contentType, authorization, body string
}

// stub is a loopback provider: it answers every path with one status and fixture, and
// records what it was sent.
type stub struct {
	*httptest.Server
	mu       sync.Mutex
	requests []seen
	answers  map[string]answer
}

type answer struct {
	status  int
	fixture string
	raw     string
}

func newStub(t *testing.T, answers map[string]answer) *stub {
	t.Helper()
	s := &stub{answers: answers}
	s.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		s.mu.Lock()
		s.requests = append(s.requests, seen{
			path: r.URL.Path, query: r.URL.RawQuery, contentType: r.Header.Get("Content-Type"),
			authorization: r.Header.Get("Authorization"), body: string(body),
		})
		s.mu.Unlock()
		a, ok := s.answers[r.URL.Path]
		if !ok {
			http.Error(w, "no fixture for this path", http.StatusTeapot)
			return
		}
		payload := []byte(a.raw)
		if a.fixture != "" {
			if payload, err = os.ReadFile("testdata/" + a.fixture); err != nil {
				t.Error(err)
			}
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(a.status)
		if _, err := w.Write(payload); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(s.Close)
	return s
}

func (s *stub) only(t *testing.T) seen {
	t.Helper()
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.requests) != 1 {
		t.Fatalf("the stub saw %d requests, want 1", len(s.requests))
	}
	return s.requests[0]
}

func (s *stub) count() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.requests)
}

func ecKeyPEM(t *testing.T) (string, *ecdsa.PublicKey) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	return string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})), &key.PublicKey
}

func newClient(t *testing.T, s *stub, change func(*oauthproviders.Config)) *oauthproviders.Client {
	t.Helper()
	applePEM, _ := ecKeyPEM(t)
	cfg := oauthproviders.Config{
		Google:         oauthproviders.Google{ClientID: "google-client-test", ClientSecret: "google-secret-synthetic"},
		Apple:          oauthproviders.Apple{ClientID: "com.example.signin", TeamID: "TEAMTEST01", KeyID: "KEYTEST001", PrivateKeyPEM: applePEM},
		BaseURL:        "https://api.example.test",
		FirebaseAPIKey: apiKey,
		ProjectID:      "project-test",
		Bearer:         func(context.Context) (string, error) { return "bearer-synthetic", nil },
		Endpoints:      oauthproviders.Endpoints{GoogleToken: s.URL + "/token", AppleToken: s.URL + "/auth/token", Identity: s.URL},
		Dial:           (&net.Dialer{Timeout: time.Second}).DialContext,
		Clock:          fixedClock(),
	}
	if change != nil {
		change(&cfg)
	}
	client, err := oauthproviders.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	return client
}

func TestGoogleExchangeSendsPythonsFormAndReturnsBothTokens(t *testing.T) {
	t.Parallel()
	s := newStub(t, map[string]answer{"/token": {status: 200, fixture: "google_token_ok.json"}})
	ctx, call := live(t)
	got, err := newClient(t, s, nil).Exchange(ctx, call, rules.ProviderGoogle, "provider code+1")
	if err != nil {
		t.Fatal(err)
	}
	want := authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: "aGVhZGVy.cGF5bG9hZA.c2lnbmF0dXJl", AccessToken: "access-token-synthetic-google"}
	if got != want {
		t.Errorf("credentials %+v", got)
	}
	req := s.only(t)
	// The field order and encoding of Python's httpx form (routers/auth.py:920-929).
	wantBody := "code=provider+code%2B1&client_id=google-client-test&client_secret=google-secret-synthetic" +
		"&redirect_uri=https%3A%2F%2Fapi.example.test%2Fv1%2Fauth%2Fcallback%2Fgoogle&grant_type=authorization_code"
	if req.body != wantBody || req.contentType != "application/x-www-form-urlencoded" {
		t.Errorf("body %q\nwant %q (%s)", req.body, wantBody, req.contentType)
	}
}

func TestExchangeFailuresAreTyped(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name     string
		provider rules.Provider
		answer   answer
		want     error
	}{
		{"Google refuses the code", rules.ProviderGoogle, answer{status: 400, fixture: "provider_invalid_grant.json"}, authsession.ErrRefused},
		{"Google answers 500", rules.ProviderGoogle, answer{status: 500, raw: "oops"}, authsession.ErrRefused},
		{"Google answers without an access token", rules.ProviderGoogle, answer{status: 200, fixture: "google_token_no_access_token.json"}, authsession.ErrIncomplete},
		{"Google answers 200 with something that is not JSON", rules.ProviderGoogle, answer{status: 200, raw: "<html>"}, authsession.ErrUnreachable},
		{"Google answers more than the response bound", rules.ProviderGoogle, answer{status: 200, raw: `{"id_token":"` + strings.Repeat("a", 70<<10) + `"}`}, authsession.ErrUnreachable},
		{"Apple refuses the code", rules.ProviderApple, answer{status: 400, fixture: "provider_invalid_grant.json"}, authsession.ErrRefused},
		{"Apple answers without an ID token", rules.ProviderApple, answer{status: 200, fixture: "apple_token_no_id_token.json"}, authsession.ErrIncomplete},
		{"Apple answers 200 with something that is not JSON", rules.ProviderApple, answer{status: 200, raw: "not json"}, authsession.ErrUnreachable},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s := newStub(t, map[string]answer{"/token": tc.answer, "/auth/token": tc.answer})
			ctx, call := live(t)
			_, err := newClient(t, s, nil).Exchange(ctx, call, tc.provider, "provider-code")
			if !errors.Is(err, tc.want) {
				t.Fatalf("err = %v, want %v", err, tc.want)
			}
			if strings.Contains(err.Error(), "synthetic") || strings.Contains(err.Error(), "http") {
				t.Fatalf("the error carries remote text or a URL: %v", err)
			}
		})
	}
}

func TestUnreachableProviderIsTypedAndNamesNoURL(t *testing.T) {
	t.Parallel()
	s := newStub(t, nil)
	client := newClient(t, s, nil)
	s.Close()
	ctx, call := live(t)
	_, err := client.Exchange(ctx, call, rules.ProviderGoogle, "provider-code")
	if !errors.Is(err, authsession.ErrUnreachable) {
		t.Fatalf("exchange: %v, want ErrUnreachable", err)
	}
	_, err = client.SignIn(ctx, call, authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: "a.b.c"})
	if !errors.Is(err, authsession.ErrUnreachable) || strings.Contains(err.Error(), apiKey) || strings.Contains(err.Error(), "127.0.0.1") {
		t.Fatalf("sign-in: %v, want ErrUnreachable with no URL or key", err)
	}
}

func TestProviderWithoutConfigurationIsNotCalled(t *testing.T) {
	t.Parallel()
	changes := map[string]func(*oauthproviders.Config){
		"no Google client secret": func(c *oauthproviders.Config) { c.Google.ClientSecret = "" },
		"no Apple key id":         func(c *oauthproviders.Config) { c.Apple.KeyID = "" },
		"no base URL":             func(c *oauthproviders.Config) { c.BaseURL = "" },
	}
	for name, change := range changes {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			s := newStub(t, nil)
			ctx, call := live(t)
			client := newClient(t, s, change)
			provider := rules.ProviderGoogle
			if strings.Contains(name, "Apple") {
				provider = rules.ProviderApple
			}
			if _, err := client.Exchange(ctx, call, provider, "c"); !errors.Is(err, authsession.ErrNotConfigured) {
				t.Fatalf("err = %v, want ErrNotConfigured", err)
			}
			if s.count() != 0 {
				t.Fatal("an unconfigured provider was called")
			}
		})
	}
}

func TestAppleExchangeSignsAClientSecretApplesWay(t *testing.T) {
	t.Parallel()
	applePEM, public := ecKeyPEM(t)
	s := newStub(t, map[string]answer{"/auth/token": {status: 200, fixture: "apple_token_no_access_token.json"}})
	ctx, call := live(t)
	client := newClient(t, s, func(c *oauthproviders.Config) { c.Apple.PrivateKeyPEM = applePEM })
	got, err := client.Exchange(ctx, call, rules.ProviderApple, "apple-code-1")
	if err != nil {
		t.Fatal(err)
	}
	if got.Provider != rules.ProviderApple || got.IDToken == "" || got.AccessToken != "" {
		t.Errorf("credentials %+v: Apple's access token is optional", got)
	}
	req := s.only(t)
	fields := rules.ParseForm(req.body)
	secret, _ := fields.Last("client_secret")
	order := []string{"client_id=", "&client_secret=", "&code=apple-code-1", "&grant_type=authorization_code",
		"&redirect_uri=https%3A%2F%2Fapi.example.test%2Fv1%2Fauth%2Fcallback%2Fapple"}
	at := 0
	for _, part := range order {
		next := strings.Index(req.body[at:], part)
		if next < 0 {
			t.Fatalf("form %q lacks %q in Python's order", req.body, part)
		}
		at += next
	}
	parts := strings.Split(secret, ".")
	if len(parts) != 3 {
		t.Fatalf("client secret is not a JWT")
	}
	header, claims := decodePart(t, parts[0]), decodePart(t, parts[1])
	if string(header) != `{"alg":"ES256","kid":"KEYTEST001","typ":"JWT"}` {
		t.Errorf("header %s", header)
	}
	now := fixedClock().T.Unix()
	wantClaims := `{"iss":"TEAMTEST01","iat":1767323045,"exp":1767326645,"aud":"https://appleid.apple.com","sub":"com.example.signin"}`
	if string(claims) != wantClaims || now != 1767323045 {
		t.Errorf("claims %s\nwant   %s", claims, wantClaims)
	}
	signature, err := base64.RawURLEncoding.DecodeString(parts[2])
	if err != nil || len(signature) != 64 {
		t.Fatalf("signature is %d bytes, want r||s of 64", len(signature))
	}
	digest := sha256.Sum256([]byte(parts[0] + "." + parts[1]))
	r, sig := new(big.Int).SetBytes(signature[:32]), new(big.Int).SetBytes(signature[32:])
	if !ecdsa.Verify(public, digest[:], r, sig) {
		t.Fatal("the client secret does not verify with the configured key")
	}
}

func TestAppleKeyThatCannotSignIsASecretError(t *testing.T) {
	t.Parallel()
	rsaKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(rsaKey)
	if err != nil {
		t.Fatal(err)
	}
	keys := map[string]string{
		"text that is not PEM": "not a key",
		"an RSA key":           string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})),
	}
	for name, key := range keys {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			s := newStub(t, nil)
			ctx, call := live(t)
			client := newClient(t, s, func(c *oauthproviders.Config) { c.Apple.PrivateKeyPEM = key })
			if _, err := client.Exchange(ctx, call, rules.ProviderApple, "c"); !errors.Is(err, authsession.ErrSecret) {
				t.Fatalf("err = %v, want ErrSecret", err)
			}
			if s.count() != 0 {
				t.Fatal("Apple was called without a client secret")
			}
		})
	}
}

func TestSignInSendsPythonsBodyAndReportsTheAccount(t *testing.T) {
	t.Parallel()
	s := newStub(t, map[string]answer{"/v1/accounts:signInWithIdp": {status: 200, fixture: "signin_new_user.json"}})
	ctx, call := live(t)
	account, err := newClient(t, s, nil).SignIn(ctx, call, authsession.Credentials{
		Provider: rules.ProviderApple, IDToken: "aGVhZGVy.YXBwbGU.c2lnbmF0dXJl", AccessToken: "access-token_synthetic.apple~1",
	})
	if err != nil {
		t.Fatal(err)
	}
	if account != (authsession.Account{UID: "uid-test-new", NewUser: true, Named: false}) {
		t.Errorf("account %+v", account)
	}
	req := s.only(t)
	// For tokens in the base64url alphabet these are the bytes Python sends
	// (routers/auth.py:1110-1130).
	wantBody := `{"postBody":"id_token=aGVhZGVy.YXBwbGU.c2lnbmF0dXJl&providerId=apple.com&access_token=access-token_synthetic.apple~1",` +
		`"requestUri":"http://localhost","returnIdpCredential":true,"returnSecureToken":true}`
	if req.body != wantBody || req.query != "key="+apiKey || req.contentType != "application/json" {
		t.Errorf("body %s\nwant %s\nquery %s", req.body, wantBody, req.query)
	}
}

func TestSignInEncodesReservedCharactersInTokens(t *testing.T) {
	t.Parallel()
	s := newStub(t, map[string]answer{"/v1/accounts:signInWithIdp": {status: 200, fixture: "signin_existing_user.json"}})
	ctx, call := live(t)
	account, err := newClient(t, s, nil).SignIn(ctx, call, authsession.Credentials{
		Provider: rules.ProviderGoogle, IDToken: "a.b.c", AccessToken: "ya29.a+b/c=d&providerId=other",
	})
	if err != nil || !account.Named || account.NewUser {
		t.Fatalf("account %+v, err %v", account, err)
	}
	var sent struct {
		PostBody string `json:"postBody"`
	}
	if err := json.Unmarshal([]byte(s.only(t).body), &sent); err != nil {
		t.Fatal(err)
	}
	want := "id_token=a.b.c&providerId=google.com&access_token=ya29.a%2Bb%2Fc%3Dd%26providerId%3Dother"
	if sent.PostBody != want {
		t.Errorf("postBody %q, want %q", sent.PostBody, want)
	}
}

func TestSignInThatFirebaseDidNotCompleteMintsNothing(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		answer answer
		want   error
	}{
		{"Firebase asks for confirmation by the account's owner", answer{status: 200, fixture: "signin_need_confirmation.json"}, authsession.ErrIncomplete},
		{"Firebase names an account but issues no ID token", answer{status: 200, fixture: "signin_no_id_token.json"}, authsession.ErrIncomplete},
		{"Firebase answers with no account", answer{status: 200, raw: `{}`}, authsession.ErrIncomplete},
		{"Firebase refuses the credential", answer{status: 400, fixture: "signin_refused.json"}, authsession.ErrRefused},
		{"Firebase answers something that is not JSON", answer{status: 200, raw: "nope"}, authsession.ErrUnreachable},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s := newStub(t, map[string]answer{"/v1/accounts:signInWithIdp": tc.answer})
			ctx, call := live(t)
			account, err := newClient(t, s, nil).SignIn(ctx, call, authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: "a.b.c"})
			if !errors.Is(err, tc.want) || account.UID != "" {
				t.Fatalf("account %+v, err %v, want %v and no uid", account, err, tc.want)
			}
		})
	}
	t.Run("no API key makes no call", func(t *testing.T) {
		t.Parallel()
		s := newStub(t, nil)
		ctx, call := live(t)
		client := newClient(t, s, func(c *oauthproviders.Config) { c.FirebaseAPIKey = "" })
		if _, err := client.SignIn(ctx, call, authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: "a.b.c"}); !errors.Is(err, authsession.ErrNotConfigured) || s.count() != 0 {
			t.Fatalf("err %v, calls %d", err, s.count())
		}
	})
}

func TestSetDisplayNameUpdatesTheAccountWithABearer(t *testing.T) {
	t.Parallel()
	s := newStub(t, map[string]answer{"/v1/projects/project-test/accounts:update": {status: 200, raw: `{}`}})
	ctx, call := live(t)
	if err := newClient(t, s, nil).SetDisplayName(ctx, call, "uid-test-new", "Ada Lovelace"); err != nil {
		t.Fatal(err)
	}
	req := s.only(t)
	if req.authorization != "Bearer bearer-synthetic" || req.body != `{"displayName":"Ada Lovelace","localId":"uid-test-new"}` {
		t.Errorf("request %+v", req)
	}
	unconfigured := newClient(t, s, func(c *oauthproviders.Config) { c.Bearer = nil })
	if err := unconfigured.SetDisplayName(ctx, call, "uid-test-new", "Ada"); !errors.Is(err, authsession.ErrNotConfigured) {
		t.Fatalf("without a bearer: %v", err)
	}
}

func TestEndedCallMakesNoRequest(t *testing.T) {
	t.Parallel()
	s := newStub(t, nil)
	client := newClient(t, s, nil)
	_, call := live(t)
	// A test's Call ends when the test does, which is when its cleanups run.
	t.Cleanup(func() {
		_, err := client.Exchange(context.Background(), call, rules.ProviderGoogle, "c")
		if !errors.Is(err, context.Canceled) || s.count() != 0 {
			t.Errorf("err %v, calls %d", err, s.count())
		}
	})
}

func TestProductionDialRefusesAPrivateAddress(t *testing.T) {
	t.Parallel()
	s := newStub(t, map[string]answer{"/token": {status: 200, fixture: "google_token_ok.json"}})
	ctx, call := live(t)
	// With no Dial the client connects only to public addresses, so the loopback stub is
	// out of reach: an endpoint that resolves inward is never called.
	client := newClient(t, s, func(c *oauthproviders.Config) { c.Dial = nil })
	if _, err := client.Exchange(ctx, call, rules.ProviderGoogle, "c"); !errors.Is(err, authsession.ErrUnreachable) || s.count() != 0 {
		t.Fatalf("err %v, calls %d", err, s.count())
	}
}

func TestNewRefusesAnUnsafeConfig(t *testing.T) {
	t.Parallel()
	bad := map[string]oauthproviders.Config{
		"no clock":                     {},
		"an endpoint with credentials": {Clock: fixedClock(), Endpoints: oauthproviders.Endpoints{Identity: "https://user:pw@example.test"}},
		"an endpoint with a query":     {Clock: fixedClock(), Endpoints: oauthproviders.Endpoints{GoogleToken: "https://example.test/token?x=1"}},
		"an endpoint that is not http": {Clock: fixedClock(), Endpoints: oauthproviders.Endpoints{AppleToken: "ftp://example.test/token"}},
	}
	for name, cfg := range bad {
		if _, err := oauthproviders.New(cfg); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}
