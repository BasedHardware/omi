package apix_test

import (
	"context"
	"errors"
	"maps"
	"net/http"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reproduces get_current_user_uid's header checks and verify_token's admin form,
// backend/utils/other/endpoints.py:157-188,346-360, for every recorded Authorization header.
func TestUserAuthMatchesPythonForEveryRecordedHeader(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)))
	for _, tc := range v.Bearer {
		name := "no header"
		headers := map[string]string{}
		if tc.Authorization != nil {
			headers["Authorization"] = *tc.Authorization
			name = strings.ReplaceAll(*tc.Authorization, testAdminKey, "<key>")
		}
		t.Run("authorization "+name, func(t *testing.T) {
			t.Parallel()
			got := b.do(t, request{method: "GET", path: "/v1/things/7", headers: headers})
			if tc.Python.Status == 0 {
				uid, isText := tc.Python.Returned.(string)
				if !isText {
					t.Fatalf("Python returned %v, not a uid", tc.Python.Returned)
				}
				if got.Code != http.StatusOK || !sameBody(t, got.Body.Bytes(), echoed{Tenant: uid, Class: "admin_key_uid", ID: "7"}) {
					t.Fatalf("Python accepted uid %v; Go answered %d %s", tc.Python.Returned, got.Code, got.Body)
				}
				return
			}
			if got.Code != tc.Python.Status || !sameBody(t, got.Body.Bytes(), detailOf(tc.Python.Detail)) {
				t.Fatalf("Go answered %d %s, Python %d %v", got.Code, got.Body, tc.Python.Status, tc.Python.Detail)
			}
		})
	}
}

// The impersonation form is counted apart, so it can be measured and later removed
// (contracts section 11, "not departures").
func TestAdminImpersonationIsCountedWithItsOwnReason(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)))
	if got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusOK {
		t.Fatalf("status %d", got.Code)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "GET", "2xx", apix.ReasonAdminImpersonation); n != 1 {
		t.Fatalf("admin_impersonation counted %v times", n)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "GET", "2xx", apix.ReasonOK); n != 0 {
		t.Fatalf("an impersonated request was also counted as ok (%v)", n)
	}
}

// ADMIN_KEY_AUTH_ENABLED=false turns the form off (endpoints.py:179).
func TestAdminImpersonationCanBeTurnedOff(t *testing.T) {
	t.Parallel()
	headerOnly, err := apix.NewAdminKey(testAdminKey, false)
	if err != nil {
		t.Fatal(err)
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)), withAuth(apix.AuthAdminKeyUID, headerOnly))
	got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusUnauthorized || !sameBody(t, got.Body.Bytes(), detailOf("Invalid authorization token")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if _, err := apix.NewAdminKey("short", true); err == nil {
		t.Fatal("a 5-byte admin key was accepted")
	}
}

func adminPolicy() apix.Policy {
	p := userPolicy()
	p.Auth, p.Deletion, p.Surface = []apix.AuthClass{apix.AuthAdminKey}, apix.GateNone, apix.SurfaceAdmin
	return p
}

// Reproduces has_valid_admin_key (backend/utils/admin_key.py:7-14) for every recorded
// candidate, and the two refusal texts (backend/routers/announcements.py:213-215,
// backend/routers/fair_use_admin.py:117-118).
func TestAdminKeyMatchesPythonForEveryRecordedCandidate(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	b := newBench(t, unitOf(route("POST", "/v1/admin/things", adminPolicy(), echo)))
	for _, header := range []string{"secret-key", "X-Admin-Key"} {
		refusal := "You are not authorized to perform this action"
		if header == "X-Admin-Key" {
			refusal = "Invalid admin key"
		}
		for _, tc := range v.Admin {
			if tc.Presented == nil || *tc.Presented == "" {
				continue
			}
			got := b.do(t, request{method: "POST", path: "/v1/admin/things", headers: map[string]string{header: *tc.Presented}})
			if tc.Python {
				if got.Code != http.StatusOK || !sameBody(t, got.Body.Bytes(), echoed{Class: "admin_key"}) {
					t.Errorf("%s: Python accepts the key; Go answered %d %s", header, got.Code, got.Body)
				}
				continue
			}
			if got.Code != http.StatusForbidden || !sameBody(t, got.Body.Bytes(), detailOf(refusal)) {
				t.Errorf("%s: Python refuses the candidate; Go answered %d %s", header, got.Code, got.Body)
			}
		}
	}
}

// A5: a request with no admin header at all is 403 with the admin detail.
func TestA5MissingAdminKeyIs403(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("POST", "/v1/admin/things", adminPolicy(), echo)))
	got := b.do(t, request{method: "POST", path: "/v1/admin/things"})
	if got.Code != http.StatusForbidden || !sameBody(t, got.Body.Bytes(), detailOf("You are not authorized to perform this action")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := b.requests(t, "things", "/v1/admin/things", "POST", "4xx", apix.ReasonForbidden); n != 1 {
		t.Fatalf("forbidden counted %v times", n)
	}
	// The admin key in the header form never makes a user: a user route refuses it.
	user := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)))
	if got := user.do(t, request{method: "GET", path: "/v1/things/7", headers: map[string]string{"X-Admin-Key": testAdminKey}}); got.Code != http.StatusUnauthorized {
		t.Fatalf("a user route answered %d to a bare admin key", got.Code)
	}
}

// Reproduces verify_configured_cloud_tasks_oidc, backend/utils/cloud_tasks.py:745-776, for
// every recorded case. The token validator is the recorder's: it knows three tokens.
func TestInternalOIDCMatchesPythonForEveryRecordedCase(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	policy := adminPolicy()
	policy.Auth, policy.Surface = []apix.AuthClass{apix.AuthInternalOIDC}, apix.SurfaceInternalTask
	claimsOf := map[string]map[string]any{}
	for _, tc := range v.OIDC {
		if tc.Claims != nil {
			claimsOf[strings.TrimPrefix(tc.Headers["authorization"], "Bearer ")] = tc.Claims
		}
	}
	for _, tc := range v.OIDC {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			var sawAudience string
			oidc, err := apix.NewInternalOIDC(apix.OIDCConfig{Audience: tc.Audience, Invoker: tc.Invoker},
				func(_ context.Context, token, audience string) (*idtoken.Payload, error) {
					sawAudience = audience
					claims, known := claimsOf[token]
					if !known {
						return nil, errors.New("refused")
					}
					return &idtoken.Payload{Claims: claims}, nil
				})
			if err != nil {
				t.Fatal(err)
			}
			b := newBench(t, unitOf(route("POST", "/internal/things", policy, echo)), withAuth(apix.AuthInternalOIDC, oidc))
			headers := maps.Clone(tc.Headers)
			got := b.do(t, request{method: "POST", path: "/internal/things", headers: headers})
			if tc.Python.Status == 0 {
				if got.Code != http.StatusOK || sawAudience != tc.Audience {
					t.Fatalf("Python accepts; Go answered %d %s (audience %q)", got.Code, got.Body, sawAudience)
				}
				return
			}
			if got.Code != tc.Python.Status || !sameBody(t, got.Body.Bytes(), detailOf(tc.Python.Detail)) {
				t.Fatalf("Go answered %d %s, Python %d %v", got.Code, got.Body, tc.Python.Status, tc.Python.Detail)
			}
		})
	}
	if _, err := apix.NewInternalOIDC(apix.OIDCConfig{}, nil); err == nil {
		t.Fatal("an OIDC authenticator with no validator was accepted")
	}
}

// A BodyNone signed link is verified by the route's own rule with a nil body.
func TestSignedTokenRouteIsVerifiedByItsOwnRule(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
	policy.MaxBodyBytes = apix.BodyNone
	signed := route("POST", "/v1/links/{id}", policy, echo)
	signed.Verify = func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		if in.Body != nil {
			return apix.Principal{}, &apix.Error{Status: 500, Reason: apix.ReasonUnknown, Detail: "the verifier was handed the body"}
		}
		if in.Header("X-Signature") != "good:"+in.Path("id") {
			return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid signature"}
		}
		return apix.Principal{Tenant: "uid-test-link"}, nil
	}
	b := newBench(t, unitOf(signed))
	ok := b.do(t, request{method: "POST", path: "/v1/links/9", body: "x", headers: map[string]string{"X-Signature": "good:9"}})
	if ok.Code != http.StatusOK || !sameBody(t, ok.Body.Bytes(), echoed{Tenant: "uid-test-link", Class: "signed_token", ID: "9"}) {
		t.Fatalf("got %d %s", ok.Code, ok.Body)
	}
	bad := b.do(t, request{method: "POST", path: "/v1/links/9", body: "x", headers: map[string]string{"X-Signature": "good:8"}})
	if bad.Code != http.StatusForbidden || !sameBody(t, bad.Body.Bytes(), detailOf("Invalid signature")) {
		t.Fatalf("got %d %s", bad.Code, bad.Body)
	}
}

// A user mechanism that accepts without naming the user is refused, not served.
func TestAUserAuthenticatorThatNamesNoTenantIsRefused(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)), withAuth(apix.AuthFirebaseUser, anonymous{}))
	got := b.do(t, request{method: "GET", path: "/v1/things/7"})
	if got.Code != http.StatusInternalServerError || !sameBody(t, got.Body.Bytes(), detailOf("Internal Server Error")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
}

type anonymous struct{}

func (anonymous) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return apix.Principal{}, nil
}

// A4: an Authenticator identifies and does nothing else. It is handed every header and no
// body, so it cannot act on what the request asks for.
func TestA4AuthenticationReceivesNoBodyAndWritesNothing(t *testing.T) {
	t.Parallel()
	spy := &inputSpy{}
	policy := userPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", policy, echo)), withAuth(apix.AuthFirebaseUser, spy))
	got := b.do(t, request{method: "POST", path: "/v1/things/7?q=1", body: `{"secret":"body"}`, headers: map[string]string{
		"Authorization": "Bearer t", "X-App-Platform": "ios",
	}})
	if got.Code != http.StatusOK {
		t.Fatalf("status %d %s", got.Code, got.Body)
	}
	if spy.body != nil {
		t.Fatalf("the authenticator was handed the body %q", spy.body)
	}
	if spy.authorization != "Bearer t" || spy.platform != "ios" || spy.id != "7" || spy.query != "1" {
		t.Fatalf("the authenticator did not see the headers and path: %+v", spy)
	}
	if b.gate.reads != 1 {
		t.Fatalf("the gate was read %d times for one request", b.gate.reads)
	}
	if len(b.limiter.keys) != 0 {
		t.Fatalf("an unlimited route spent rate slots: %v", b.limiter.keys)
	}
}

type inputSpy struct {
	body                               []byte
	authorization, platform, id, query string
}

func (s *inputSpy) Authenticate(_ context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	s.body, s.authorization, s.platform, s.id = in.Body, in.Header("Authorization"), in.Header("X-App-Platform"), in.Path("id")
	if q := in.Query("q"); len(q) == 1 {
		s.query = q[0]
	}
	return apix.Principal{Tenant: testUID}, nil
}
