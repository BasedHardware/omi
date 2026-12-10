package authsessionstore_test

import (
	"encoding/json"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
)

func TestSignInRunsAuthorizeCallbackTokenAndEachValueWorksOnce(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	w := newWorld(t, store, nil)

	state := w.begin(t, "google")
	callback, refusal := w.serve(t, googleCallback(state, "provider-code-1"))
	if refusal != nil {
		t.Fatalf("callback refused: %s", refusal.Reason)
	}
	html := string(callback.Raw)
	code := between(t, html, `const code = "`, `";`)
	if got := between(t, html, `const state = "`, `";`); got != "flow-test|client-state" {
		t.Errorf("the page echoes state %q, want the client's own", got)
	}
	wantLink := `href="omi://auth/callback?code=` + code + `&amp;state=flow-test%7Cclient-state"`
	if !strings.Contains(html, wantLink) || callback.Header["Cache-Control"] != "no-store" {
		t.Errorf("the page lacks the manual link %s or no-store", wantLink)
	}

	out, refusal := w.serve(t, token(code, true))
	if refusal != nil {
		t.Fatalf("token refused: %s", refusal.Reason)
	}
	wire, err := json.Marshal(out.Body)
	if err != nil {
		t.Fatal(err)
	}
	want := `{"provider":"google","id_token":"id-token-for-provider-code-1","access_token":"access-token-for-provider-code-1",` +
		`"provider_id":"google.com","token_type":"Bearer","expires_in":3600,"custom_token":"custom-token-for-uid-test-1"}`
	if string(wire) != want {
		t.Errorf("token body %s, want %s", wire, want)
	}
	if out.Reason != authsession.ReasonOK || out.Header["Cache-Control"] != "no-store" {
		t.Errorf("token: reason %s, headers %v", out.Reason, out.Header)
	}

	// Each single-use value is spent.
	if _, refusal := w.serve(t, googleCallback(state, "provider-code-2")); refusal == nil || refusal.Reason != authsession.ReasonSessionUnknown {
		t.Errorf("replayed callback: %v, want session_unknown", refusal)
	}
	if _, refusal := w.serve(t, token(code, false)); refusal == nil || refusal.Reason != authsession.ReasonCodeUnknown {
		t.Errorf("replayed token: %v, want code_unknown", refusal)
	}
	if got := w.providers.calls.Load(); got != 1 {
		t.Errorf("the provider was called %d times, want once: a replayed callback makes no call", got)
	}
}

func TestOneCodeRedeemsOnceUnderConcurrency(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	w := newWorld(t, store, nil)
	const rounds, racers = 40, 2
	for range rounds {
		code := w.grantCode(t)
		var wg sync.WaitGroup
		start := make(chan struct{})
		reasons := make([]authsession.Reason, racers)
		for i := range racers {
			wg.Go(func() {
				<-start
				out, refusal := w.serve(t, token(code, false))
				if refusal != nil {
					reasons[i] = refusal.Reason
					return
				}
				reasons[i] = out.Reason
			})
		}
		close(start)
		wg.Wait()
		ok, unknown := 0, 0
		for _, r := range reasons {
			switch r {
			case authsession.ReasonOK:
				ok++
			case authsession.ReasonCodeUnknown:
				unknown++
			}
		}
		if ok != 1 || unknown != racers-1 {
			t.Fatalf("one code, %d requests: %d succeeded and %d saw code_unknown (%v); want exactly 1 and %d",
				racers, ok, unknown, reasons, racers-1)
		}
	}
}

func TestOneStateIsTakenOnceUnderConcurrency(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	w := newWorld(t, store, nil)
	const rounds = 20
	for round := range rounds {
		state := w.begin(t, "google")
		var wg sync.WaitGroup
		start := make(chan struct{})
		refused := make([]bool, 2)
		for i := range 2 {
			wg.Go(func() {
				<-start
				_, refusal := w.serve(t, googleCallback(state, "provider-code"))
				refused[i] = refusal != nil && refusal.Reason == authsession.ReasonSessionUnknown
			})
		}
		close(start)
		wg.Wait()
		if refused[0] == refused[1] {
			t.Fatalf("two callbacks with one state: refused=%v, want exactly one", refused)
		}
		if got := w.providers.calls.Load(); got != int64(round+1) {
			t.Fatalf("after %d rounds the provider was called %d times: the losing callback must not call it", round+1, got)
		}
	}
}

func TestAuthorizeRefusals(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	w := newWorld(t, store, nil)
	with := func(name, value string) request {
		r := authorize("google")
		for i, kv := range r.query {
			if kv[0] == name {
				r.query[i][1] = value
			}
		}
		return r
	}
	without := func(name string) request {
		r := authorize("google")
		var kept [][2]string
		for _, kv := range r.query {
			if kv[0] != name {
				kept = append(kept, kv)
			}
		}
		r.query = kept
		return r
	}
	cases := []struct {
		name   string
		req    request
		status int
		reason authsession.Reason
		detail string
	}{
		{"an unknown provider is refused", with("provider", "github"), 400, authsession.ReasonProviderUnsupported, "Unsupported provider"},
		{"an https redirect is refused", with("redirect_uri", "https://example.test/cb"), 400, authsession.ReasonRedirectScheme, "redirect_uri scheme 'https' is not permitted"},
		{"a scheme outside the allow-list is refused", with("redirect_uri", "example-unlisted://auth/callback"), 400, authsession.ReasonRedirectScheme, "redirect_uri scheme 'example-unlisted' is not permitted"},
		{"http to a remote host is refused", with("redirect_uri", "http://example.test/cb"), 400, authsession.ReasonRedirectNotLoopback, "HTTP redirect_uri must point at loopback (localhost, 127.0.0.1, or ::1)"},
		{"http with userinfo is refused", with("redirect_uri", "http://example.test@localhost/cb"), 400, authsession.ReasonRedirectNotLoopback, "HTTP redirect_uri must point at loopback (localhost, 127.0.0.1, or ::1)"},
		{"an empty redirect is refused", with("redirect_uri", ""), 400, authsession.ReasonRedirectMissing, "redirect_uri is required"},
		{"a redirect with a space is refused", with("redirect_uri", "omi://auth/call back"), 400, authsession.ReasonRedirectMalformed, "redirect_uri is malformed"},
		{"a missing challenge is refused", without("code_challenge"), 400, authsession.ReasonChallengeMissing, "code_challenge is required"},
		{"a short challenge is refused", with("code_challenge", "short"), 400, authsession.ReasonChallengeMalformed, "code_challenge is malformed"},
		{"the plain method is refused", with("code_challenge_method", "plain"), 400, authsession.ReasonChallengeMethod, "code_challenge_method must be S256"},
		{"a missing method is refused", without("code_challenge_method"), 400, authsession.ReasonChallengeMethod, "code_challenge_method must be S256"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, refusal := w.serve(t, tc.req)
			if refusal == nil || refusal.Status != tc.status || refusal.Reason != tc.reason || refusal.Detail != tc.detail {
				t.Fatalf("got %+v, want %d %s %q", refusal, tc.status, tc.reason, tc.detail)
			}
		})
	}
	t.Run("a missing provider or redirect is a 422 naming both", func(t *testing.T) {
		t.Parallel()
		_, refusal := w.serve(t, request{method: "GET", pattern: "/v1/auth/authorize"})
		if refusal == nil || refusal.Status != 422 || refusal.Reason != authsession.ReasonInvalidRequest {
			t.Fatalf("got %+v", refusal)
		}
	})
	t.Run("a select_account that is not a boolean is a 422", func(t *testing.T) {
		t.Parallel()
		r := authorize("google")
		r.query = append(r.query, [2]string{"select_account", "maybe"})
		if _, refusal := w.serve(t, r); refusal == nil || refusal.Status != 422 {
			t.Fatalf("got %+v", refusal)
		}
	})
}

func TestAuthorizeAnswers(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	t.Run("google gets a 307 to the consent page with the session id as state", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		r := authorize("google")
		r.query = append(r.query, [2]string{"select_account", "true"})
		out, refusal := w.serve(t, r)
		if refusal != nil {
			t.Fatal(refusal.Reason)
		}
		location := out.Header["Location"]
		prefix := "https://accounts.google.com/o/oauth2/v2/auth?client_id=google-client-test&redirect_uri=https%3A//api.example.test/v1/auth/callback/google&response_type=code&scope=openid%20email%20profile&state="
		if out.Status != 307 || !strings.HasPrefix(location, prefix) || !strings.HasSuffix(location, "&prompt=select_account") {
			t.Fatalf("status %d location %q", out.Status, location)
		}
	})
	t.Run("apple gets a 307 with form_post", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		out, refusal := w.serve(t, authorize("apple"))
		if refusal != nil {
			t.Fatal(refusal.Reason)
		}
		prefix := "https://appleid.apple.com/auth/authorize?client_id=com.example.signin&redirect_uri=https://api.example.test/v1/auth/callback/apple&response_type=code&scope=name%20email&response_mode=form_post&state="
		if !strings.HasPrefix(out.Header["Location"], prefix) {
			t.Fatalf("location %q", out.Header["Location"])
		}
	})
	t.Run("a browser on the mobile redirect without PKCE gets the expired-link page and no session", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		r := request{method: "GET", pattern: "/v1/auth/authorize", headers: map[string]string{"accept": "text/html,application/xhtml+xml"},
			query: [][2]string{{"provider", "google"}, {"redirect_uri", appURI}}}
		out, refusal := w.serve(t, r)
		if refusal != nil || out.Status != 400 || out.Reason != authsession.ReasonLegacyClientPage ||
			string(out.Raw) != rules.LinkExpiredPage() || out.Header["Vary"] != "Accept" {
			t.Fatalf("got %+v %v", refusal, out.Header)
		}
	})
	t.Run("the same request from a client that does not accept HTML is JSON", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		r := request{method: "GET", pattern: "/v1/auth/authorize", headers: map[string]string{"accept": "application/json"},
			query: [][2]string{{"provider", "google"}, {"redirect_uri", appURI}}}
		if _, refusal := w.serve(t, r); refusal == nil || refusal.Reason != authsession.ReasonChallengeMissing {
			t.Fatalf("got %+v", refusal)
		}
	})
	t.Run("a provider with no client id is Python's 500 and stores nothing", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, func(p *authsession.Ports) { p.Consent.GoogleClientID = "" })
		_, refusal := w.serve(t, authorize("google"))
		if refusal == nil || refusal.Status != 500 || refusal.Detail != "Google client ID not configured" || refusal.Reason != authsession.ReasonProviderNotConfigured {
			t.Fatalf("got %+v", refusal)
		}
	})
	t.Run("no base URL is Python's 500", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, func(p *authsession.Ports) { p.Consent.BaseURL = "" })
		if _, refusal := w.serve(t, authorize("apple")); refusal == nil || refusal.Detail != "BASE_API_URL not configured" {
			t.Fatalf("got %+v", refusal)
		}
	})
}

func TestCallbackRefusals(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	apple := func(state, code string, extra ...[2]string) request {
		return request{method: "POST", pattern: "/v1/auth/callback/apple", form: append([][2]string{{"code", code}, {"state", state}}, extra...)}
	}
	cases := []struct {
		name   string
		err    error
		run    func(w *world, t *testing.T) request
		status int
		reason authsession.Reason
		detail string
		calls  int64
	}{
		{"a user who refused consent", nil, func(*world, *testing.T) request {
			return request{method: "GET", pattern: "/v1/auth/callback/google", query: [][2]string{{"error", "access_denied"}, {"state", "s"}}}
		}, 400, authsession.ReasonConsentCancelled, "Auth error: access_denied", 0},
		{"a provider-side error", nil, func(*world, *testing.T) request {
			return request{method: "GET", pattern: "/v1/auth/callback/google", query: [][2]string{{"error", "server_error"}}}
		}, 400, authsession.ReasonProviderError, "Auth error: server_error", 0},
		{"an error that is not an RFC code", nil, func(w *world, t *testing.T) request {
			return apple(w.begin(t, "apple"), "c", [2]string{"error", "user_cancelled_authorize"})
		}, 400, authsession.ReasonProviderErrorOther, "Auth error: user_cancelled_authorize", 0},
		{"a state nobody started", nil, func(*world, *testing.T) request { return googleCallback("no-such-session", "c") },
			400, authsession.ReasonSessionUnknown, "Invalid auth session", 0},
		{"no state at all", nil, func(*world, *testing.T) request {
			return request{method: "GET", pattern: "/v1/auth/callback/google", query: [][2]string{{"code", "c"}}}
		}, 400, authsession.ReasonSessionUnknown, "Invalid auth session", 0},
		{"a session started for the other provider", nil, func(w *world, t *testing.T) request { return googleCallback(w.begin(t, "apple"), "c") },
			400, authsession.ReasonSessionProvider, "Invalid auth session", 0},
		{"a Google callback with no code makes no provider call", nil, func(w *world, t *testing.T) request {
			return request{method: "GET", pattern: "/v1/auth/callback/google", query: [][2]string{{"state", w.begin(t, "google")}}}
		}, 400, authsession.ReasonProviderCodeMissing, "Failed to exchange Google code", 0},
		{"Google refuses the code", authsession.ErrRefused, func(w *world, t *testing.T) request { return googleCallback(w.begin(t, "google"), "c") },
			400, authsession.ReasonProviderRefused, "Failed to exchange Google code", 1},
		{"Google answers without tokens", authsession.ErrIncomplete, func(w *world, t *testing.T) request { return googleCallback(w.begin(t, "google"), "c") },
			400, authsession.ReasonProviderIncomplete, "Invalid Google token response", 1},
		{"Google cannot be reached", authsession.ErrUnreachable, func(w *world, t *testing.T) request { return googleCallback(w.begin(t, "google"), "c") },
			500, authsession.ReasonProviderUnreachable, "Internal Server Error", 1},
		{"Google is not configured", authsession.ErrNotConfigured, func(w *world, t *testing.T) request { return googleCallback(w.begin(t, "google"), "c") },
			500, authsession.ReasonProviderNotConfigured, "Google OAuth not properly configured", 1},
		{"Apple refuses the code", authsession.ErrRefused, func(w *world, t *testing.T) request { return apple(w.begin(t, "apple"), "c") },
			400, authsession.ReasonProviderRefused, "Failed to exchange Apple authorization code", 1},
		{"Apple answers without an ID token", authsession.ErrIncomplete, func(w *world, t *testing.T) request { return apple(w.begin(t, "apple"), "c") },
			400, authsession.ReasonProviderIncomplete, "No ID token received from Apple", 1},
		{"Apple cannot be reached", authsession.ErrUnreachable, func(w *world, t *testing.T) request { return apple(w.begin(t, "apple"), "c") },
			500, authsession.ReasonProviderUnreachable, "Failed to exchange Apple code for tokens", 1},
		{"Apple is not configured", authsession.ErrNotConfigured, func(w *world, t *testing.T) request { return apple(w.begin(t, "apple"), "c") },
			500, authsession.ReasonProviderNotConfigured, "Apple authentication not properly configured. Missing environment variables.", 1},
		{"the Apple client secret cannot be signed", authsession.ErrSecret, func(w *world, t *testing.T) request { return apple(w.begin(t, "apple"), "c") },
			500, authsession.ReasonProviderNotConfigured, "Failed to generate Apple client secret", 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			w := newWorld(t, store, nil)
			w.providers.err = tc.err
			_, refusal := w.serve(t, tc.run(w, t))
			if refusal == nil || refusal.Status != tc.status || refusal.Reason != tc.reason || refusal.Detail != tc.detail {
				t.Fatalf("got %+v, want %d %s %q", refusal, tc.status, tc.reason, tc.detail)
			}
			if got := w.providers.calls.Load(); got != tc.calls {
				t.Fatalf("provider calls = %d, want %d", got, tc.calls)
			}
		})
	}
	t.Run("an Apple callback without code or state is a 422", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		_, refusal := w.serve(t, request{method: "POST", pattern: "/v1/auth/callback/apple", form: [][2]string{{"error", "access_denied"}}})
		if refusal == nil || refusal.Status != 422 {
			t.Fatalf("got %+v", refusal)
		}
	})
	t.Run("a failed exchange still spends the state", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		w.providers.err = authsession.ErrUnreachable
		state := w.begin(t, "google")
		if _, refusal := w.serve(t, googleCallback(state, "c")); refusal == nil {
			t.Fatal("the exchange did not fail")
		}
		w.providers.err = nil
		if _, refusal := w.serve(t, googleCallback(state, "c")); refusal == nil || refusal.Reason != authsession.ReasonSessionUnknown {
			t.Fatalf("second callback: %+v, want session_unknown", refusal)
		}
	})
}

func TestAppleCallbackCarriesTheFirstAuthorizationName(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	w := newWorld(t, store, nil)
	w.identity.account = authsession.Account{UID: "uid-test-apple", Named: false}
	out, refusal := w.serve(t, request{method: "POST", pattern: "/v1/auth/callback/apple", form: [][2]string{
		{"code", "apple-code-1"}, {"state", w.begin(t, "apple")},
		{"user", `{"name": {"firstName": "Ada", "lastName": "Lovelace"}, "email": "synthetic@example.test"}`},
	}})
	if refusal != nil {
		t.Fatal(refusal.Reason)
	}
	code := between(t, string(out.Raw), `const code = "`, `";`)
	if _, refusal := w.serve(t, token(code, true)); refusal != nil {
		t.Fatal(refusal.Reason)
	}
	if len(w.identity.named) != 1 || w.identity.named[0] != "uid-test-apple=Ada Lovelace" {
		t.Fatalf("display names set: %v, want the name once for the new account", w.identity.named)
	}
}

func TestTokenRefusals(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	edit := func(name, value string) func(r *request) {
		return func(r *request) {
			for i, kv := range r.form {
				if kv[0] == name {
					r.form[i][1] = value
				}
			}
		}
	}
	cases := []struct {
		name   string
		change func(r *request)
		custom bool
		ports  func(w *world)
		status int
		reason authsession.Reason
		detail string
	}{
		{"a grant type other than authorization_code", edit("grant_type", "refresh_token"), false, nil, 400, authsession.ReasonGrantUnsupported, "Unsupported grant type"},
		{"a code nobody issued", edit("code", "no-such-code"), false, nil, 400, authsession.ReasonCodeUnknown, "Invalid or expired code"},
		{"another redirect URI", edit("redirect_uri", "omi-computer://auth/callback"), false, nil, 400, authsession.ReasonRedirectMismatch, "redirect_uri mismatch"},
		{"the redirect URI in another case", edit("redirect_uri", "OMI://auth/callback"), false, nil, 400, authsession.ReasonRedirectMismatch, "redirect_uri mismatch"},
		{"no verifier", edit("code_verifier", ""), false, nil, 400, authsession.ReasonVerifierMissing, "code_verifier is required"},
		{"a verifier too short to be one", edit("code_verifier", "short"), false, nil, 400, authsession.ReasonVerifierMalformed, "code_verifier is malformed"},
		{"a well-formed verifier for another challenge", edit("code_verifier", strings.Repeat("a", 43)), false, nil, 400, authsession.ReasonVerifierMismatch, "invalid code_verifier"},
		{"the challenge sent as the verifier", edit("code_verifier", challenge), false, nil, 400, authsession.ReasonVerifierMismatch, "invalid code_verifier"},
		{"Firebase refuses the credential", nil, true, func(w *world) { w.identity.err = authsession.ErrRefused }, 502, authsession.ReasonIdentityRefused, "Failed to generate authentication token"},
		{"Firebase reports no completed sign-in", nil, true, func(w *world) { w.identity.err = authsession.ErrIncomplete }, 502, authsession.ReasonIdentityIncomplete, "Failed to generate authentication token"},
		{"Firebase cannot be reached", nil, true, func(w *world) { w.identity.err = authsession.ErrUnreachable }, 502, authsession.ReasonIdentityUnreachable, "Failed to generate authentication token"},
		{"no Firebase API key", nil, true, func(w *world) { w.identity.err = authsession.ErrNotConfigured }, 502, authsession.ReasonIdentityNotConfigured, "Failed to generate authentication token"},
		{"Firebase reports no uid", nil, true, func(w *world) { w.identity.account = authsession.Account{} }, 502, authsession.ReasonIdentityIncomplete, "Failed to generate authentication token"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			w := newWorld(t, store, nil)
			if tc.ports != nil {
				tc.ports(w)
			}
			r := token(w.grantCode(t), tc.custom)
			if tc.change != nil {
				tc.change(&r)
			}
			_, refusal := w.serve(t, r)
			if refusal == nil || refusal.Status != tc.status || refusal.Reason != tc.reason || refusal.Detail != tc.detail {
				t.Fatalf("got %+v, want %d %s %q", refusal, tc.status, tc.reason, tc.detail)
			}
		})
	}
	t.Run("a refused redemption still spends the code", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		code := w.grantCode(t)
		wrong := token(code, false)
		edit("code_verifier", strings.Repeat("a", 43))(&wrong)
		if _, refusal := w.serve(t, wrong); refusal == nil || refusal.Reason != authsession.ReasonVerifierMismatch {
			t.Fatalf("got %+v", refusal)
		}
		if _, refusal := w.serve(t, token(code, false)); refusal == nil || refusal.Reason != authsession.ReasonCodeUnknown {
			t.Fatalf("the right verifier after a wrong one: %+v, want code_unknown", refusal)
		}
	})
	t.Run("a missing field is a 422", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, nil)
		_, refusal := w.serve(t, request{method: "POST", pattern: "/v1/auth/token", form: [][2]string{{"grant_type", "authorization_code"}}})
		if refusal == nil || refusal.Status != 422 || refusal.Reason != authsession.ReasonInvalidRequest {
			t.Fatalf("got %+v", refusal)
		}
	})
	t.Run("no signer is Python's 502 with its own reason", func(t *testing.T) {
		t.Parallel()
		w := newWorld(t, store, func(p *authsession.Ports) { p.Minter = minter{err: authsession.ErrNotConfigured} })
		_, refusal := w.serve(t, token(w.grantCode(t), true))
		if refusal == nil || refusal.Status != 502 || refusal.Reason != authsession.ReasonMintUnavailable {
			t.Fatalf("got %+v", refusal)
		}
	})
}

func TestStoreDownFailsClosedOnEveryRoute(t *testing.T) {
	t.Parallel()
	w := newWorld(t, deadStore(t), nil)
	for name, r := range map[string]request{
		"authorize": authorize("google"),
		"callback":  googleCallback("some-state", "provider-code"),
		"token":     token("some-code", true),
	} {
		_, refusal := w.serve(t, r)
		if refusal == nil || refusal.Status != 503 || refusal.Reason != authsession.ReasonStoreUnavailable ||
			refusal.Detail != "Sign-in is temporarily unavailable" || refusal.Header["Retry-After"] == "" {
			t.Errorf("%s: %+v, want 503 store_unavailable", name, refusal)
		}
	}
	if got := w.providers.calls.Load(); got != 0 {
		t.Errorf("the provider was called %d times while the store was down", got)
	}
}

func TestLocalDevRouteDoesNotExistWithoutTheEmulator(t *testing.T) {
	t.Parallel()
	store, _ := openStore(t)
	w := newWorld(t, store, nil)
	_, refusal := w.serve(t, request{method: "POST", pattern: "/v1/auth/local-dev/custom-token", form: [][2]string{{"uid", "uid-test-1"}}})
	if refusal == nil || refusal.Status != 404 || refusal.Detail != "Not Found" || refusal.Reason != authsession.ReasonLocalDevDisabled {
		t.Fatalf("got %+v", refusal)
	}
}
