package authsessionstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// RFC 7636 appendix B.
const (
	verifier  = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
	challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
	appURI    = "omi://auth/callback"
)

func live(t *testing.T) (context.Context, apix.Call) {
	t.Helper()
	return t.Context(), apitest.CallForTest(t, "")
}

func openStore(t *testing.T) (*authsessionstore.Store, *redisx.Client) {
	t.Helper()
	client := redistest.Open(t, os.Getenv)
	store, err := authsessionstore.New(client, rules.DefaultSchemes())
	if err != nil {
		t.Fatal(err)
	}
	return store, client
}

// deadStore is a store whose Redis refuses every connection.
func deadStore(t *testing.T) *authsessionstore.Store {
	t.Helper()
	client, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 200 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	store, err := authsessionstore.New(client, rules.DefaultSchemes())
	if err != nil {
		t.Fatal(err)
	}
	return store
}

func binding(t *testing.T, p rules.Provider) authsession.Binding {
	t.Helper()
	redirect, refusal := rules.ParseRedirectURI(appURI, rules.DefaultSchemes())
	if refusal != nil {
		t.Fatal(refusal.Detail)
	}
	c, refusal := rules.ParseChallenge(challenge, "S256")
	if refusal != nil {
		t.Fatal(refusal.Detail)
	}
	return authsession.Binding{
		Provider: p, Redirect: redirect, Challenge: c, FlowID: "flow-test",
		CreatedAt: time.Date(2026, 1, 2, 3, 4, 5, 500_000_000, time.UTC),
	}
}

func ttl(t *testing.T, seconds int) rules.TTL {
	t.Helper()
	v, ok := rules.NewTTL(seconds)
	if !ok {
		t.Fatalf("%d is not a lifetime", seconds)
	}
	return v
}

// providers is the Providers port for tests: it counts calls and answers with synthetic
// tokens or a fixed error.
type providers struct {
	calls atomic.Int64
	err   error
}

func (p *providers) Exchange(_ context.Context, _ apix.Call, provider rules.Provider, code string) (authsession.Credentials, error) {
	p.calls.Add(1)
	if p.err != nil {
		return authsession.Credentials{}, p.err
	}
	return authsession.Credentials{
		Provider: provider, IDToken: "id-token-for-" + code, AccessToken: "access-token-for-" + code,
	}, nil
}

// identity is the Identity port for tests.
type identity struct {
	mu      sync.Mutex
	account authsession.Account
	err     error
	named   []string
}

func (i *identity) SignIn(context.Context, apix.Call, authsession.Credentials) (authsession.Account, error) {
	return i.account, i.err
}

func (i *identity) SetDisplayName(_ context.Context, _ apix.Call, uid, name string) error {
	i.mu.Lock()
	defer i.mu.Unlock()
	i.named = append(i.named, uid+"="+name)
	return nil
}

type minter struct{ err error }

func (m minter) Mint(_ context.Context, _ apix.Call, uid string) (string, error) {
	return "custom-token-for-" + uid, m.err
}

// world is a unit wired to a real Redis store and the test ports.
type world struct {
	unit      apix.Unit
	providers *providers
	identity  *identity
	store     *authsessionstore.Store
}

func newWorld(t *testing.T, store *authsessionstore.Store, change func(*authsession.Ports)) *world {
	t.Helper()
	w := &world{
		providers: &providers{},
		identity:  &identity{account: authsession.Account{UID: "uid-test-1", Named: true}},
		store:     store,
	}
	ports := authsession.Ports{
		Store: store, Providers: w.providers, Identity: w.identity, Minter: minter{},
		Referrals: authsession.NoReferrals{}, IDs: authsessionstore.IDs{},
		Clock:   clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)},
		Consent: authsession.Consent{BaseURL: "https://api.example.test", GoogleClientID: "google-client-test", AppleClientID: "com.example.signin"},
		Schemes: rules.DefaultSchemes(),
	}
	if change != nil {
		change(&ports)
	}
	w.unit = authsession.Unit(ports)
	if len(w.unit.Routes) == 0 {
		t.Fatal("the unit did not mount: a port is missing")
	}
	return w
}

// request is one request to a route: query pairs for GET, form pairs for POST.
type request struct {
	method, pattern string
	query, form     [][2]string
	headers         map[string]string
}

func (w *world) serve(t *testing.T, r request) (response, *apix.Error) {
	t.Helper()
	ctx, call := live(t)
	in := apix.Input{
		Path: func(string) string { return "" },
		Query: func(name string) []string {
			var out []string
			for _, kv := range r.query {
				if kv[0] == name {
					out = append(out, kv[1])
				}
			}
			return out
		},
		Header: func(name string) string {
			if name == "content-type" && r.form != nil {
				return "application/x-www-form-urlencoded"
			}
			return r.headers[name]
		},
	}
	var pairs []string
	for _, kv := range r.form {
		pairs = append(pairs, rules.QuotePlus(kv[0])+"="+rules.QuotePlus(kv[1]))
	}
	in.Body = []byte(strings.Join(pairs, "&"))
	for _, route := range w.unit.Routes {
		if route.Method != r.method || route.Pattern != r.pattern {
			continue
		}
		out, err := route.Handle(ctx, call, in)
		if err == nil {
			return render(t, out), nil
		}
		var refusal *apix.Error
		if !errors.As(err, &refusal) {
			t.Fatalf("%s %s: an error the unit did not classify: %v", r.method, r.pattern, err)
		}
		return response{}, refusal
	}
	t.Fatalf("no route %s %s", r.method, r.pattern)
	return response{}, nil
}

// response is an Output as a client would receive it.
type response struct {
	Status int
	Header map[string]string
	// Raw is a streamed body (the HTML pages); Body is a JSON body, marshalled.
	Raw  string
	Body string
}

// buffer collects a streamed body.
type buffer struct{ strings.Builder }

func (*buffer) Flush() error { return nil }

func render(t *testing.T, out apix.Output) response {
	t.Helper()
	r := response{Status: out.Status, Header: out.Header}
	if r.Status == 0 {
		r.Status = 200
	}
	if out.Stream != nil {
		var b buffer
		if err := out.Stream(t.Context(), &b); err != nil {
			t.Fatal(err)
		}
		r.Raw = b.String()
	}
	if out.Body != nil {
		body, err := json.Marshal(out.Body)
		if err != nil {
			t.Fatal(err)
		}
		r.Body = string(body)
	}
	return r
}

func authorize(provider string) request {
	return request{method: "GET", pattern: "/v1/auth/authorize", query: [][2]string{
		{"provider", provider}, {"redirect_uri", appURI}, {"state", "flow-test|client-state"},
		{"code_challenge", challenge}, {"code_challenge_method", "S256"},
	}}
}

func googleCallback(state, code string) request {
	return request{method: "GET", pattern: "/v1/auth/callback/google", query: [][2]string{{"code", code}, {"state", state}}}
}

func token(code string, custom bool) request {
	r := request{method: "POST", pattern: "/v1/auth/token", form: [][2]string{
		{"grant_type", "authorization_code"}, {"code", code}, {"redirect_uri", appURI}, {"code_verifier", verifier},
	}}
	if custom {
		r.form = append(r.form, [2]string{"use_custom_token", "true"})
	}
	return r
}

// scriptString returns the script string literal that follows before in a page, up to its
// closing quote, failing the test when either end is absent.
func scriptString(t *testing.T, s, before string) string {
	t.Helper()
	const after = `";`
	_, rest, ok := strings.Cut(s, before)
	if !ok {
		t.Fatalf("%q not found", before)
	}
	value, _, ok := strings.Cut(rest, after)
	if !ok {
		t.Fatalf("%q not found after %q", after, before)
	}
	return value
}

// present reports whether Redis holds a record under key.
func present(ctx context.Context, t *testing.T, client *redisx.Client, key string) bool {
	t.Helper()
	_, ok, err := client.Get(ctx, key)
	if err != nil {
		t.Fatal(err)
	}
	return ok
}

// begin runs authorize and returns the session id the provider would send back as state.
func (w *world) begin(t *testing.T, provider string) string {
	t.Helper()
	out, refusal := w.serve(t, authorize(provider))
	if refusal != nil {
		t.Fatalf("authorize refused: %s", refusal.Reason)
	}
	_, id, ok := strings.Cut(out.Header["Location"], "&state=")
	if out.Status != 307 || !ok {
		t.Fatalf("authorize: status %d, location has no state", out.Status)
	}
	return id
}

// grantCode runs authorize and the Google callback and returns the one-time code.
func (w *world) grantCode(t *testing.T) string {
	t.Helper()
	out, refusal := w.serve(t, googleCallback(w.begin(t, "google"), "provider-code-1"))
	if refusal != nil {
		t.Fatalf("callback refused: %s", refusal.Reason)
	}
	return scriptString(t, out.Raw, `const code = "`)
}
