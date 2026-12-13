package authsession

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// RFC 7636 appendix B.
const (
	testVerifier  = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
	testChallenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
	testRedirect  = "omi://auth/callback"
)

func testBinding(t *testing.T) Binding {
	t.Helper()
	redirect, refusal := rules.ParseRedirectURI(testRedirect, rules.DefaultSchemes())
	if refusal != nil {
		t.Fatal(refusal.Detail)
	}
	challenge, refusal := rules.ParseChallenge(testChallenge, "S256")
	if refusal != nil {
		t.Fatal(refusal.Detail)
	}
	return Binding{Provider: rules.ProviderGoogle, Redirect: redirect, Challenge: challenge, CreatedAt: time.Unix(1, 0)}
}

func testGrant(t *testing.T) Grant {
	t.Helper()
	session, err := NewSession(testBinding(t), "", false)
	if err != nil {
		t.Fatal(err)
	}
	grant, err := session.Grant(Credentials{Provider: rules.ProviderGoogle, IDToken: "id-token-synthetic", AccessToken: "access-token-synthetic"})
	if err != nil {
		t.Fatal(err)
	}
	return grant
}

func TestSignInRecordCannotBeBuiltFromUncheckedValues(t *testing.T) {
	t.Parallel()
	good := testBinding(t)
	cases := map[string]func(b *Binding){
		"no provider":              func(b *Binding) { b.Provider = 0 },
		"a redirect never parsed":  func(b *Binding) { b.Redirect = rules.RedirectURI{} },
		"a challenge never parsed": func(b *Binding) { b.Challenge = rules.Challenge{} },
	}
	for name, breakIt := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := good
			breakIt(&b)
			if _, err := NewSession(b, "", false); err == nil {
				t.Error("a session was built")
			}
			if _, err := RestoreGrant(b, Credentials{Provider: rules.ProviderGoogle, IDToken: "t"}); err == nil {
				t.Error("a grant was built")
			}
		})
	}
	session, err := NewSession(good, "", false)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := session.Grant(Credentials{Provider: rules.ProviderApple, IDToken: "t"}); err == nil {
		t.Error("a Google session granted Apple credentials")
	}
	if _, err := session.Grant(Credentials{Provider: rules.ProviderGoogle}); err == nil {
		t.Error("a grant was built without an ID token")
	}
}

func TestGrantIsRedeemedOnlyByItsRedirectAndVerifier(t *testing.T) {
	t.Parallel()
	grant := testGrant(t)
	cases := []struct {
		name, redirect, verifier string
		cause                    rules.Cause // zero means redeemed
	}{
		{"the redirect URI and the verifier redeem it", testRedirect, testVerifier, 0},
		{"another redirect URI is refused before the verifier is read", "omi-computer://auth/callback", testVerifier, rules.CauseRedirectMismatch},
		{"the redirect URI with a suffix is refused", testRedirect + "/", testVerifier, rules.CauseRedirectMismatch},
		{"an empty redirect URI is refused", "", testVerifier, rules.CauseRedirectMismatch},
		{"no verifier is refused", testRedirect, "", rules.CauseVerifierMissing},
		{"a malformed verifier is refused", testRedirect, "too-short", rules.CauseVerifierMalformed},
		{"a verifier one character off is refused", testRedirect, testVerifier[:42] + "l", rules.CauseVerifierMismatch},
		{"the challenge itself is not a verifier", testRedirect, testChallenge, rules.CauseVerifierMismatch},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			credentials, refusal := grant.Redeem(tc.redirect, tc.verifier)
			switch {
			case tc.cause == 0 && (refusal != nil || credentials.IDToken != "id-token-synthetic"):
				t.Fatalf("not redeemed: %+v", refusal)
			case tc.cause != 0 && (refusal == nil || refusal.Cause != tc.cause):
				t.Fatalf("refusal %+v, want cause %d", refusal, tc.cause)
			case tc.cause != 0 && credentials != (Credentials{}):
				t.Fatal("a refused redemption returned credentials")
			}
		})
	}
}

func TestVerifierCheckMatchesPython(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("rules/testdata/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		Verifier []struct {
			OK        bool    `json:"ok"`
			Detail    string  `json:"detail"`
			Verifier  *string `json:"verifier"`
			Challenge *string `json:"challenge"`
			Method    *string `json:"method"`
		} `json:"verifier"`
	}
	if err := json.Unmarshal(data, &vectors); err != nil || len(vectors.Verifier) < 10 {
		t.Fatalf("vectors: %v (%d)", err, len(vectors.Verifier))
	}
	str := func(s *string) string {
		if s == nil {
			return ""
		}
		return *s
	}
	for _, v := range vectors.Verifier {
		challenge, refusal := rules.ParseChallenge(str(v.Challenge), str(v.Method))
		if refusal == nil {
			b := testBinding(t)
			b.Challenge = challenge
			grant, err := RestoreGrant(b, Credentials{Provider: rules.ProviderGoogle, IDToken: "t"})
			if err != nil {
				t.Fatal(err)
			}
			_, refusal = grant.Redeem(testRedirect, str(v.Verifier))
		}
		if (refusal == nil) != v.OK || (refusal != nil && refusal.Detail != v.Detail) {
			t.Errorf("verifier %q against %q: %+v, Python ok=%v %q", str(v.Verifier), str(v.Challenge), refusal, v.OK, v.Detail)
		}
	}
}

func TestReasonsAreAClosedListOfMetricSafeNames(t *testing.T) {
	t.Parallel()
	safe := regexp.MustCompile(`^[a-z][a-z0-9_]*$`)
	seen := make(map[apix.Reason]bool)
	for _, r := range Reasons() {
		if seen[r] || !safe.MatchString(string(r)) {
			t.Errorf("reason %q is repeated or not a metric-safe token", r)
		}
		seen[r] = true
	}
	source, err := os.ReadFile("reasons.go")
	if err != nil {
		t.Fatal(err)
	}
	declared := regexp.MustCompile(`Reason = "([a-z0-9_]+)"`).FindAllStringSubmatch(string(source), -1)
	if len(declared) != len(seen) {
		t.Fatalf("reasons.go declares %d reasons, Reasons() lists %d", len(declared), len(seen))
	}
	for _, m := range declared {
		if !seen[apix.Reason(m[1])] {
			t.Errorf("reason %q is declared but not listed", m[1])
		}
	}
}

func TestEveryRuleCauseHasItsOwnReason(t *testing.T) {
	t.Parallel()
	seen := make(map[apix.Reason]rules.Cause)
	for cause := rules.CauseRedirectMissing; cause <= rules.CauseRedirectMismatch; cause++ {
		reason := causeReason(cause)
		if reason == apix.ReasonInvalidRequest {
			t.Errorf("cause %d has no reason", cause)
		}
		if other, dup := seen[reason]; dup {
			t.Errorf("causes %d and %d share reason %s", other, cause, reason)
		}
		seen[reason] = cause
	}
}

// refusingStore fails the test if a handler reaches Redis.
type refusingStore struct{ t *testing.T }

func (s refusingStore) StartSession(context.Context, apix.Call, string, Session, rules.TTL) error {
	s.t.Error("the store was reached")
	return ErrUnavailable
}

func (s refusingStore) TakeSession(context.Context, apix.Call, string) (Session, error) {
	s.t.Error("the store was reached")
	return Session{}, ErrUnavailable
}

func (s refusingStore) IssueGrant(context.Context, apix.Call, string, Grant, rules.TTL) error {
	s.t.Error("the store was reached")
	return ErrUnavailable
}

func (s refusingStore) RedeemGrant(context.Context, apix.Call, string) (Grant, error) {
	s.t.Error("the store was reached")
	return Grant{}, ErrUnavailable
}

type noProviders struct{}

func (noProviders) Exchange(context.Context, apix.Call, rules.Provider, string) (Credentials, error) {
	return Credentials{}, ErrUnreachable
}

type noIdentity struct{}

func (noIdentity) SignIn(context.Context, apix.Call, Credentials) (Account, error) {
	return Account{}, ErrUnreachable
}
func (noIdentity) SetDisplayName(context.Context, apix.Call, string, string) error { return nil }

type noMinter struct{}

func (noMinter) Mint(context.Context, apix.Call, string) (string, error) { return "", ErrNotConfigured }

type noIDs struct{}

func (noIDs) New() (string, error) { return "00000000-0000-4000-8000-000000000000", nil }

func testPorts(t *testing.T) Ports {
	t.Helper()
	return Ports{
		Store: refusingStore{t: t}, Providers: noProviders{}, Identity: noIdentity{}, Minter: noMinter{},
		Referrals: NoReferrals{}, IDs: noIDs{}, Clock: clock.Fixed{T: time.Unix(1, 0)},
		Consent: Consent{BaseURL: "https://api.example.test", GoogleClientID: "g", AppleClientID: "a"},
		Schemes: rules.DefaultSchemes(),
	}
}

func TestUnitMountsFiveRoutesEachWithAFullPolicy(t *testing.T) {
	t.Parallel()
	unit := Unit(testPorts(t))
	want := []string{
		"GET /v1/auth/authorize", "GET /v1/auth/callback/google", "POST /v1/auth/callback/apple",
		"POST /v1/auth/token", "POST /v1/auth/local-dev/custom-token",
	}
	if unit.Name != "authsession" || len(unit.Routes) != len(want) || len(unit.Reasons) != len(Reasons()) {
		t.Fatalf("unit %s: %d routes, %d reasons", unit.Name, len(unit.Routes), len(unit.Reasons))
	}
	bodyless := map[string]bool{"GET": true, "POST": false}
	for i, route := range unit.Routes {
		p := route.Policy
		if route.Method+" "+route.Pattern != want[i] || route.Handle == nil {
			t.Errorf("route %d is %s %s", i, route.Method, route.Pattern)
		}
		if len(p.Auth) != 1 || p.Auth[0] != apix.AuthNone || p.RateLimit != apix.NoRateLimit() || p.Timeout == "" ||
			p.MaxBodyBytes == 0 || p.Surface == "" || p.DataDomain != apix.DomainAuth || p.Deletion != apix.GateNone {
			t.Errorf("%s has a partial policy: %+v", want[i], p)
		}
		if bodyless[route.Method] != (p.MaxBodyBytes == apix.BodyNone) {
			t.Errorf("%s: body bound %d does not fit its method", want[i], p.MaxBodyBytes)
		}
	}
}

func TestAuthorizeRefusalThroughHTTPShell(t *testing.T) {
	t.Parallel()
	api := apitest.Open(t, Unit(testPorts(t)), apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
	})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/auth/authorize?provider=unsupported&redirect_uri=omi://auth/callback", nil)
	rec := httptest.NewRecorder()
	api.Handler().ServeHTTP(rec, req)

	var body struct {
		Detail string `json:"detail"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if rec.Code != http.StatusBadRequest || body.Detail != "Unsupported provider" {
		t.Fatalf("authorize returned %d, %s", rec.Code, rec.Body)
	}
}

func TestAuthorizeServesExpiredLinkPageThroughHTTPShell(t *testing.T) {
	t.Parallel()
	api := apitest.Open(t, Unit(testPorts(t)), apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
	})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/auth/authorize?provider=google&redirect_uri="+testRedirect, nil)
	req.Header.Set("Accept", "text/html")
	rec := httptest.NewRecorder()
	api.Handler().ServeHTTP(rec, req)

	if rec.Code != http.StatusBadRequest ||
		rec.Header().Get("Content-Type") != "text/html; charset=utf-8" ||
		rec.Header().Get("Cache-Control") != "no-store" ||
		rec.Header().Get("Content-Length") != strconv.Itoa(rec.Body.Len()) ||
		rec.Body.String() != rules.LinkExpiredPage() {
		t.Fatalf("authorize returned %d, headers %v, body %q", rec.Code, rec.Header(), rec.Body)
	}
}

func TestUnitDoesNotMountWithAMissingPort(t *testing.T) {
	t.Parallel()
	breaks := map[string]func(p *Ports){
		"no store":      func(p *Ports) { p.Store = nil },
		"no providers":  func(p *Ports) { p.Providers = nil },
		"no identity":   func(p *Ports) { p.Identity = nil },
		"no minter":     func(p *Ports) { p.Minter = nil },
		"no referrals":  func(p *Ports) { p.Referrals = nil },
		"no ids":        func(p *Ports) { p.IDs = nil },
		"no clock":      func(p *Ports) { p.Clock = nil },
		"no allow-list": func(p *Ports) { p.Schemes = rules.Schemes{} },
	}
	for name, breakIt := range breaks {
		p := testPorts(t)
		breakIt(&p)
		if unit := Unit(p); p.Validate() == nil || len(unit.Routes) != 0 || unit.Name != UnitName {
			t.Errorf("%s: the unit mounted", name)
		}
	}
}

func input(query map[string][]string, headers map[string]string, body string) apix.Input {
	return apix.Input{
		Path:   func(string) string { return "" },
		Query:  func(name string) []string { return query[name] },
		Header: func(name string) string { return headers[name] },
		Body:   []byte(body),
	}
}

func TestRequestsAreRefusedAtTheBoundaryBeforeAnyPort(t *testing.T) {
	t.Parallel()
	unit := Unit(testPorts(t))
	form := map[string]string{"content-type": "application/x-www-form-urlencoded; charset=utf-8"}
	cases := []struct {
		name  string
		route int
		in    apix.Input
		locs  string
	}{
		{"authorize without provider or redirect", 0, input(nil, nil, ""), `["query","provider"] ["query","redirect_uri"]`},
		{"authorize with a select_account that is not a boolean", 0,
			input(map[string][]string{"provider": {"google"}, "redirect_uri": {testRedirect}, "select_account": {"maybe"}}, nil, ""),
			`["query","select_account"]`},
		{"an Apple callback without code or state", 2, input(nil, form, "error=access_denied"), `["body","code"] ["body","state"]`},
		{"an Apple callback with an empty code", 2, input(nil, form, "code=&state=s"), `["body","code"]`},
		{"a token request without its required fields", 3, input(nil, form, "code_verifier=v"), `["body","grant_type"] ["body","code"] ["body","redirect_uri"]`},
		{"a token request that is not a form", 3, input(nil, map[string]string{"content-type": "application/json"}, `{"grant_type":"authorization_code","code":"c","redirect_uri":"r"}`),
			`["body","grant_type"] ["body","code"] ["body","redirect_uri"]`},
		{"a token request with a use_custom_token that is not a boolean", 3,
			input(nil, form, "grant_type=authorization_code&code=c&redirect_uri=r&use_custom_token=perhaps"), `["body","use_custom_token"]`},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, err := unit.Routes[tc.route].Handle(t.Context(), apixtest.NewCall(t.Context(), t, apixtest.Spec{Unit: UnitName}), tc.in)
			var refusal *apix.Error
			if !errors.As(err, &refusal) || refusal.Status != 422 || refusal.Reason != apix.ReasonInvalidRequest {
				t.Fatalf("got %v, want a 422", err)
			}
			body, err := json.Marshal(refusal.Detail)
			if err != nil {
				t.Fatal(err)
			}
			var entries []struct {
				Type string `json:"type"`
				Loc  []any  `json:"loc"`
				Msg  string `json:"msg"`
			}
			if err := json.Unmarshal(body, &entries); err != nil {
				t.Fatal(err)
			}
			var locs []string
			for _, e := range entries {
				loc, err := json.Marshal(e.Loc)
				if err != nil || e.Type == "" || e.Msg == "" {
					t.Fatalf("entry %+v is not FastAPI's shape", e)
				}
				locs = append(locs, string(loc))
			}
			if got := strings.Join(locs, " "); got != tc.locs {
				t.Fatalf("locs %s, want %s", got, tc.locs)
			}
		})
	}
}

func TestRequestWithoutAFormDefaultsAreFastAPIs(t *testing.T) {
	t.Parallel()
	form := map[string]string{"content-type": "application/x-www-form-urlencoded"}
	token, refusal := decodeToken(input(nil, form, "grant_type=authorization_code&code=c&redirect_uri=r&use_custom_token="))
	if refusal != nil || token.customToken || token.verifier != "" {
		t.Errorf("an empty use_custom_token is the default false: %+v %v", token, refusal)
	}
	dev, refusal := decodeLocalDev(input(nil, form, ""))
	if refusal != nil || dev.uid != "local-dev-user" || dev.email != "" {
		t.Errorf("local-dev defaults: %+v", dev)
	}
	google, refusal := decodeGoogleCallback(input(map[string][]string{"state": {"first", "last"}}, nil, ""))
	if refusal != nil || google.state != "last" || google.code != "" {
		t.Errorf("the last repeated query value wins: %+v", google)
	}
	authorize, refusal := decodeAuthorize(input(
		map[string][]string{"provider": {"google"}, "redirect_uri": {testRedirect}, "state": {""}},
		map[string]string{"accept": "text/html"}, ""))
	if refusal != nil || !authorize.stated || authorize.state != "" || !authorize.acceptsHTML {
		t.Errorf("authorize: %+v", authorize)
	}
}

func TestEncodedResponsesAreNeverCacheable(t *testing.T) {
	t.Parallel()
	outputs := map[string]apix.Output{
		"the callback page":     encodePage(page{html: "<html>"}),
		"the token response":    encodeToken(tokenWire{}),
		"the expired-link page": encodeRedirect(redirect{page: "<html>"}),
		"the local-dev token":   encodeLocalDev(localDevWire{}),
	}
	for name, out := range outputs {
		if out.Header["Cache-Control"] != "no-store" {
			t.Errorf("%s: headers %v", name, out.Header)
		}
		if strings.Contains(name, "page") != (string(out.Raw) == "<html>" && out.Header["Content-Type"] == "text/html; charset=utf-8") {
			t.Errorf("%s: a page is HTML sent as it is, anything else is JSON", name)
		}
	}
	to := encodeRedirect(redirect{location: "https://provider.example.test/consent"})
	if to.Status != 307 || to.Header["Location"] == "" || to.Raw != nil || to.Body != nil {
		t.Errorf("redirect %+v", to)
	}
	if storeDown().Status != 503 || storeDown().Header["Retry-After"] == "" {
		t.Error("a store outage is not a retryable 503")
	}
}
