package apix_test

import (
	"context"
	"errors"
	"net/http"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func limitedPolicy(outage apix.RateOutage) apix.Policy {
	p := userPolicy()
	p.RateLimit = apix.RateLimit{Name: "conversations:merge", Subject: apix.SubjectUID, Max: 5, Window: time.Hour, Outage: outage}
	return p
}

// Reproduces _enforce_rate_limit's refusal, backend/utils/other/endpoints.py:782-790: the
// request past the maximum is 429 with Python's detail and three headers. (The arithmetic
// against a real Redis is TestWindowAndDecideMatchPythonForEveryRecordedSequence and the
// apiratelimit adapter's tests.)
func TestRateLimitedRouteAnswersPythons429(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", limitedPolicy(apix.OutageAllow), echo)))
	for i := range 5 {
		if got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusOK {
			t.Fatalf("request %d answered %d", i+1, got.Code)
		}
	}
	got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusTooManyRequests || !sameBody(t, got.Body.Bytes(), detailOf("Rate limit exceeded. Try again in 3600s.")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	for header, want := range map[string]string{"Retry-After": "3600", "X-RateLimit-Limit": "5", "X-RateLimit-Remaining": "0"} {
		if got.Header().Get(header) != want {
			t.Errorf("%s = %q, want %q", header, got.Header().Get(header), want)
		}
	}
	if !slices.Equal(b.limiter.keys[:1], []string{"rl:conversations:merge:" + testUID}) {
		t.Fatalf("counter key = %v: Python's is rl:{policy}:{uid}", b.limiter.keys[:1])
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "4xx", apix.ReasonRateLimited); n != 1 {
		t.Fatalf("rate_limited counted %v times", n)
	}
	// Another tenant has its own counter.
	if other := b.do(t, request{method: "POST", path: "/v1/things/7", uid: "uid-test-2"}); other.Code != http.StatusOK {
		t.Fatalf("another tenant answered %d", other.Code)
	}
}

// Reproduces the Redis-error branch, endpoints.py:770-777: a fail-open route serves, a
// fail-closed route answers 503. The fail-open path is counted, never silent.
func TestLimiterOutageIsAllowedOrRefusedByPolicy(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	if v.RateLimit.Outage.FailOpen.Status != 0 {
		t.Fatal("Python no longer serves a fail-open route during an outage")
	}
	open := newBench(t, unitOf(route("POST", "/v1/things/{id}", limitedPolicy(apix.OutageAllow), echo)))
	open.limiter.err = errors.New("redis down")
	if got := open.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusOK {
		t.Fatalf("a fail-open route answered %d", got.Code)
	}
	if n := open.fallbacks(t, "things", "outage_allowed"); n != 1 {
		t.Fatalf("the fail-open request was counted %v times", n)
	}

	closed := newBench(t, unitOf(route("POST", "/v1/things/{id}", limitedPolicy(apix.OutageRefuse), echo)))
	closed.limiter.err = errors.New("redis down")
	got := closed.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
	want := v.RateLimit.Outage.FailClosed
	if got.Code != want.Status || !sameBody(t, got.Body.Bytes(), detailOf(want.Detail)) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := closed.requests(t, "things", "/v1/things/{id}", "POST", "5xx", apix.ReasonLimiterUnavailable); n != 1 {
		t.Fatalf("limiter_unavailable counted %v times", n)
	}
	if n := closed.fallbacks(t, "things", "outage_allowed"); n != 0 {
		t.Fatalf("a refused request was counted as a fallback (%v)", n)
	}
}

// Reproduces shadow mode, endpoints.py:779-782: a refusal is reported and the request served.
func TestLimiterShadowModeCountsAndAllows(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", limitedPolicy(apix.OutageAllow), echo)))
	b.limiter.shadow = true
	for i, python := range v.RateLimit.Shadow {
		got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
		if (got.Code == http.StatusOK) != (python.Status == 0) {
			t.Fatalf("request %d: Go %d, Python status %d", i+1, got.Code, python.Status)
		}
	}
	if want := float64(len(v.RateLimit.Shadow) - 5); b.fallbacks(t, "things", "shadow_refusal") != want {
		t.Fatalf("shadow refusals counted %v, want %v", b.fallbacks(t, "things", "shadow_refusal"), want)
	}
}

// A3: an IP-keyed limit counts in the shared limiter under rl:{policy}:{address}, so every
// replica spends one budget.
func TestA3IPSubjectCountsInTheSharedLimiter(t *testing.T) {
	t.Parallel()
	policy := publicPolicy()
	policy.RateLimit = apix.RateLimit{Name: "things:public", Subject: apix.SubjectIP, Max: 2, Window: time.Minute, Outage: apix.OutageAllow}
	b := newBench(t, unitOf(route("GET", "/v1/public", policy, echo)))
	forwarded := map[string]string{"X-Forwarded-For": "198.51.100.77"}
	for i := range 2 {
		if got := b.do(t, request{method: "GET", path: "/v1/public", headers: forwarded}); got.Code != http.StatusOK {
			t.Fatalf("request %d answered %d", i+1, got.Code)
		}
	}
	got := b.do(t, request{method: "GET", path: "/v1/public", headers: forwarded})
	if got.Code != http.StatusTooManyRequests || !sameBody(t, got.Body.Bytes(), detailOf("Rate limit exceeded. Try again in 60s.")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	// With no trusted proxy the forwarded header is the client's own claim and is ignored:
	// the key is the connection's address (httptest's is 192.0.2.1).
	if want := "rl:things:public:192.0.2.1"; b.limiter.keys[0] != want {
		t.Fatalf("key = %q, want %q", b.limiter.keys[0], want)
	}
	proxied := newBench(t, unitOf(route("GET", "/v1/public", policy, echo)), withConfig(func(c *apix.Config) { c.TrustedProxyHops = 1 }))
	proxied.do(t, request{method: "GET", path: "/v1/public", headers: forwarded})
	if want := "rl:things:public:198.51.100.77"; proxied.limiter.keys[0] != want {
		t.Fatalf("behind one trusted proxy the key = %q, want %q", proxied.limiter.keys[0], want)
	}
}

type keyAuth struct{ principal apix.Principal }

func (k keyAuth) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return k.principal, nil
}

// Reproduces rate_limit_key_for_context, endpoints.py:794-805: an API-key route counts by
// the key identity its authenticator computed, and refuses a principal that has none.
func TestAPIKeySubjectUsesThePrincipalsRateKey(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Auth, policy.Surface = []apix.AuthClass{apix.AuthDevAPIKey}, apix.SurfaceDeveloperAPI
	policy.RateLimit = apix.RateLimit{Name: "dev:memories", Subject: apix.SubjectAppKey, Max: 3, Window: time.Hour, Outage: apix.OutageRefuse}
	withKey := keyAuth{apix.Principal{Tenant: testUID, RateKey: "app:app-test-1:key:key-test-1", Scopes: []string{"memories.read"}}}
	b := newBench(t, unitOf(route("GET", "/v1/dev/things/{id}", policy, echo)), withAuth(apix.AuthDevAPIKey, withKey))
	if got := b.do(t, request{method: "GET", path: "/v1/dev/things/7"}); got.Code != http.StatusOK {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if want := "rl:dev:memories:app:app-test-1:key:key-test-1"; b.limiter.keys[0] != want {
		t.Fatalf("key = %q, want %q", b.limiter.keys[0], want)
	}

	noKey := newBench(t, unitOf(route("GET", "/v1/dev/things/{id}", policy, echo)),
		withAuth(apix.AuthDevAPIKey, keyAuth{apix.Principal{Tenant: testUID}}))
	got := noKey.do(t, request{method: "GET", path: "/v1/dev/things/7"})
	if got.Code != http.StatusForbidden || !sameBody(t, got.Body.Bytes(), detailOf("Missing API key identity")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if len(noKey.limiter.keys) != 0 {
		t.Fatal("a principal with no key identity spent a rate slot")
	}
}

// A per-uid limit on a signed-link route whose link names no owner has nothing to count by:
// Python's 401 "Authenticated subject missing" (endpoints.py:805).
func TestUIDSubjectWithNoTenantIs401(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
	policy.RateLimit = apix.RateLimit{Name: "things:link", Subject: apix.SubjectUID, Max: 3, Window: time.Hour, Outage: apix.OutageAllow}
	link := route("POST", "/v1/links/{id}", policy, echo)
	link.Verify = func(apix.Input, time.Time) (apix.Principal, *apix.Error) { return apix.Principal{}, nil }
	b := newBench(t, unitOf(link))
	got := b.do(t, request{method: "POST", path: "/v1/links/9"})
	if got.Code != http.StatusUnauthorized || !sameBody(t, got.Body.Bytes(), detailOf("Authenticated subject missing")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
}

// SubjectCustom is the unit's to enforce through its own limiter port.
func TestCustomSubjectIsLeftToTheUnit(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.RateLimit = apix.RateLimit{Name: "things:custom", Subject: apix.SubjectCustom, Max: 1, Window: time.Hour, Outage: apix.OutageRefuse}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", policy, echo)))
	for range 3 {
		if got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusOK {
			t.Fatalf("got %d", got.Code)
		}
	}
	if len(b.limiter.keys) != 0 {
		t.Fatalf("the shell counted a custom-subject policy: %v", b.limiter.keys)
	}
}
