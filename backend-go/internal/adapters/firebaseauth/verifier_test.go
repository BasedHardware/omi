package firebaseauth

import (
	"crypto"
	"crypto/rsa"
	"encoding/base64"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestVerifyAcceptsValidToken(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA(), "b": keyB()})
	v := newVerifier(t, srv.config(clk))
	for kid, key := range map[string]*rsa.PrivateKey{"a": keyA(), "b": keyB()} {
		uid, err := v.Verify(t.Context(), token(t, key, kid, validClaims(clk.Now(), "uid-"+kid)))
		if err != nil {
			t.Fatalf("kid %s: %v", kid, err)
		}
		if uid != "uid-"+kid {
			t.Fatalf("kid %s: got uid %q", kid, uid)
		}
	}
}

func TestVerifyRejectsWrongAlgorithm(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	v := newVerifier(t, srv.config(clk))
	body := validClaims(clk.Now(), "uid")
	unsigned := b64json(t, map[string]any{"alg": "none", "kid": "a"}) + "." + b64json(t, body) + "."
	cases := map[string]string{
		"none":  unsigned,
		"HS256": signHS(t, []byte("not-a-key"), map[string]any{"alg": "HS256", "kid": "a"}, body),
		"RS384": signRS(t, keyA(), crypto.SHA384, map[string]any{"alg": "RS384", "kid": "a"}, body),
		"empty": signRS(t, keyA(), crypto.SHA256, map[string]any{"kid": "a"}, body),
	}
	for name, raw := range cases {
		_, err := v.Verify(t.Context(), raw)
		if rej, ok := errors.AsType[*RejectedError](err); !ok || rej.Reason != ReasonAlgorithm {
			t.Fatalf("alg %s: got %v, want an algorithm rejection", name, err)
		}
	}
	if srv.hits.Load() != 0 {
		t.Fatalf("a refused algorithm must not reach the JWKS endpoint; got %d fetches", srv.hits.Load())
	}
}

func TestVerifyRejectsBadClaims(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	v := newVerifier(t, srv.config(clk))
	mutate := func(f func(map[string]any)) map[string]any {
		c := validClaims(clk.Now(), "uid")
		f(c)
		return c
	}
	cases := []struct {
		name   string
		claims map[string]any
		want   Reason
	}{
		{"wrong aud", mutate(func(c map[string]any) { c["aud"] = "other-project" }), ReasonAudience},
		{"aud array", mutate(func(c map[string]any) { c["aud"] = []string{testProject} }), ReasonMalformed},
		{"wrong iss", mutate(func(c map[string]any) { c["iss"] = "https://securetoken.google.com/other" }), ReasonIssuer},
		{"missing iss", mutate(func(c map[string]any) { delete(c, "iss") }), ReasonIssuer},
		{"empty sub", mutate(func(c map[string]any) { c["sub"] = "" }), ReasonSubject},
		{"missing sub", mutate(func(c map[string]any) { delete(c, "sub") }), ReasonSubject},
		{"numeric sub", mutate(func(c map[string]any) { c["sub"] = 42 }), ReasonMalformed},
		{"oversized sub", mutate(func(c map[string]any) { c["sub"] = strings.Repeat("u", 129) }), ReasonSubject},
		{"missing exp", mutate(func(c map[string]any) { delete(c, "exp") }), ReasonMalformed},
		{"missing iat", mutate(func(c map[string]any) { delete(c, "iat") }), ReasonMalformed},
		{"negative exp", mutate(func(c map[string]any) { c["exp"] = -1 }), ReasonMalformed},
		{"expired", mutate(func(c map[string]any) { c["exp"] = clk.Now().Add(-time.Second).Unix() }), ReasonExpired},
		{"future iat", mutate(func(c map[string]any) { c["iat"] = clk.Now().Add(time.Second).Unix() }), ReasonIssuedInFuture},
		{"future auth_time", mutate(func(c map[string]any) { c["auth_time"] = clk.Now().Add(time.Second).Unix() }), ReasonAuthTimeInFuture},
		{"string auth_time", mutate(func(c map[string]any) { c["auth_time"] = "soon" }), ReasonMalformed},
	}
	for _, tc := range cases {
		_, err := v.Verify(t.Context(), token(t, keyA(), "a", tc.claims))
		if err == nil {
			t.Fatalf("%s: accepted", tc.name)
		}
		wantReason(t, err, tc.want)
	}
	if _, err := v.Verify(t.Context(), token(t, keyA(), "a", mutate(func(c map[string]any) { c["sub"] = strings.Repeat("u", 128) }))); err != nil {
		t.Fatalf("a 128-character sub is within Firebase's limit: %v", err)
	}
	if _, err := v.Verify(t.Context(), token(t, keyA(), "a", mutate(func(c map[string]any) { delete(c, "auth_time") }))); err != nil {
		t.Fatalf("auth_time is optional: %v", err)
	}
}

func TestVerifyRejectsHeaderAndSignature(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	v := newVerifier(t, srv.config(clk))
	body := validClaims(clk.Now(), "uid")

	_, err := v.Verify(t.Context(), signRS(t, keyA(), crypto.SHA256, map[string]any{"alg": "RS256"}, body))
	wantReason(t, err, ReasonKeyIDMissing)

	// Signed by B but claiming A's kid.
	_, err = v.Verify(t.Context(), token(t, keyB(), "a", body))
	wantReason(t, err, ReasonSignature)

	good := token(t, keyA(), "a", body)
	parts := strings.Split(good, ".")
	tampered := parts[0] + "." + b64json(t, validClaims(clk.Now(), "someone-else")) + "." + parts[2]
	_, err = v.Verify(t.Context(), tampered)
	wantReason(t, err, ReasonSignature)

	for name, raw := range map[string]string{
		"empty":       "",
		"two parts":   parts[0] + "." + parts[1],
		"four parts":  good + ".x",
		"bad base64":  "!!." + parts[1] + "." + parts[2],
		"json header": base64.RawURLEncoding.EncodeToString([]byte("[1]")) + "." + parts[1] + "." + parts[2],
		"oversized":   strings.Repeat("a", maxTokenLen+1),
	} {
		_, err = v.Verify(t.Context(), raw)
		if err == nil {
			t.Fatalf("%s: accepted", name)
		}
		wantReason(t, err, ReasonMalformed)
	}
}

func TestVerifyClockSkewBoundaries(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	cfg := srv.config(clk)
	cfg.ClockSkew = 30 * time.Second
	v := newVerifier(t, cfg)
	now := clk.Now()
	at := func(field string, offset time.Duration) string {
		c := validClaims(now, "uid")
		c[field] = now.Add(offset).Unix()
		return token(t, keyA(), "a", c)
	}
	cases := []struct {
		name string
		raw  string
		want Reason // zero: accepted
	}{
		{"exp at -skew", at("exp", -30*time.Second), 0},
		{"exp past -skew", at("exp", -31*time.Second), ReasonExpired},
		{"iat at +skew", at("iat", 30*time.Second), 0},
		{"iat past +skew", at("iat", 31*time.Second), ReasonIssuedInFuture},
		{"auth_time at +skew", at("auth_time", 30*time.Second), 0},
		{"auth_time past +skew", at("auth_time", 31*time.Second), ReasonAuthTimeInFuture},
	}
	for _, tc := range cases {
		_, err := v.Verify(t.Context(), tc.raw)
		if tc.want == 0 {
			if err != nil {
				t.Fatalf("%s: %v", tc.name, err)
			}
			continue
		}
		wantReason(t, err, tc.want)
	}

	strict := newVerifier(t, srv.config(clk))
	_, err := strict.Verify(t.Context(), at("exp", -time.Second))
	wantReason(t, err, ReasonExpired)
	if _, err = strict.Verify(t.Context(), at("exp", 0)); err != nil {
		t.Fatalf("exp equal to now is still valid with no skew, as in google-auth: %v", err)
	}
}

func TestNewRejectsUnsafeConfig(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	cases := map[string]func(*Config){
		"no project":      func(c *Config) { c.ProjectID = "" },
		"no clock":        func(c *Config) { c.Clock = nil },
		"no client":       func(c *Config) { c.HTTPClient = nil },
		"no timeout":      func(c *Config) { c.HTTPClient = &http.Client{} },
		"long timeout":    func(c *Config) { c.HTTPClient = &http.Client{Timeout: 2 * time.Minute} },
		"http url":        func(c *Config) { c.KeysURL = "http://example.com/jwks" },
		"credentials":     func(c *Config) { c.KeysURL = "https://user:pw@example.com/jwks" },
		"negative skew":   func(c *Config) { c.ClockSkew = -time.Second },
		"large skew":      func(c *Config) { c.ClockSkew = 2 * time.Minute },
		"negative backof": func(c *Config) { c.FailureBackoff = -time.Second },
		"huge body":       func(c *Config) { c.MaxKeysBytes = 2 << 20 },
	}
	for name, mutate := range cases {
		cfg := srv.config(clk)
		mutate(&cfg)
		if _, err := New(cfg); err == nil {
			t.Fatalf("%s: accepted", name)
		}
	}
	cfg := srv.config(clk)
	cfg.KeysURL = ""
	v := newVerifier(t, cfg)
	if v.keys.url != GoogleKeysURL {
		t.Fatalf("empty KeysURL must default to Google's; got %q", v.keys.url)
	}
}

func TestReasonNamesAreClosed(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for r := ReasonMalformed; r <= ReasonAuthTimeInFuture; r++ {
		name := r.String()
		if name == "unknown" || seen[name] {
			t.Fatalf("reason %d has name %q", r, name)
		}
		seen[name] = true
	}
	if Reason(0).String() != "unknown" {
		t.Fatal("the zero reason must not name a real reason")
	}
	if (&RejectedError{Reason: ReasonExpired}).Error() != "firebaseauth: token rejected: expired" {
		t.Fatal("the rejection message must name only the reason")
	}
}
