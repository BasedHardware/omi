package payments_test

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const (
	owner         = "uid-test-payments"
	fixtureSecret = "fixture-referral-secret-0123456789"
	referralCode  = "ref1.dWlkLXRlc3QtcGF5bWVudHM.f9JJsCRbaMqUYvI94gUvzPbr7X2O8MKf_oWCmBT-xxk"
)

func serve(t *testing.T, h http.Handler, method, path, uid string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, nil)
	if uid != "" {
		req.Header.Set("Authorization", apitest.Bearer(uid))
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	return w
}

func TestReferralWireContract(t *testing.T) {
	h := apitest.Open(t, payments.Unit(payments.Ports{Config: payments.Config{
		ReferralSecret: fixtureSecret, ReferralBase: "https://api.omiapi.com/",
	}}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	link := serve(t, h, http.MethodGet, "/v1/users/me/referral", owner)
	var body map[string]string
	if err := json.Unmarshal(link.Body.Bytes(), &body); err != nil || link.Code != 200 ||
		body["referral_url"] != "https://api.omiapi.com/r/"+referralCode {
		t.Fatalf("referral link: %d %s", link.Code, link.Body)
	}
	redirect := serve(t, h, http.MethodGet, "/r/"+referralCode, "")
	if got := redirect.Header().Get("Location"); redirect.Code != 302 || redirect.Body.Len() != 0 ||
		got != "https://app.omi.me/login?referral="+referralCode+"&environment=dev" {
		t.Fatalf("redirect: %d %s %s", redirect.Code, got, redirect.Body)
	}
	cookies := redirect.Result().Cookies()
	if len(cookies) != 1 || cookies[0].Name != "omi_desktop_referral" || cookies[0].Value != referralCode ||
		cookies[0].Path != "/" || cookies[0].MaxAge != 2592000 || !cookies[0].HttpOnly || !cookies[0].Secure ||
		cookies[0].SameSite != http.SameSiteLaxMode {
		t.Fatalf("wrong referral cookie: %v", cookies)
	}
	for _, tc := range []struct {
		code, detail string
		status       int
	}{
		{referralCode + "X", "Referral link not found", 404},
		{"invalid", "Referral link not found", 404},
		{"ref2.fixture", "campaign_disabled", 503},
	} {
		w := serve(t, h, http.MethodGet, "/r/"+tc.code, "")
		if w.Code != tc.status || !strings.Contains(w.Body.String(), tc.detail) || w.Header().Get("Set-Cookie") != "" {
			t.Fatalf("capture %q: got %d %s", tc.code, w.Code, w.Body)
		}
	}
}

func TestTenantRoutesRequireAuthAndMutationRoutesAreAbsent(t *testing.T) {
	unit := payments.Unit(payments.Ports{})
	h := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for _, route := range unit.Routes {
		if route.Method != http.MethodGet {
			t.Fatalf("non-GET route: %s %s", route.Method, route.Pattern)
		}
		if strings.HasPrefix(route.Pattern, "/v1/") {
			w := serve(t, h, http.MethodGet, route.Pattern, "")
			if w.Code != 401 || strings.TrimSpace(w.Body.String()) != `{"detail":"Authorization header not found"}` {
				t.Errorf("%s: status %d, body %s", route.Pattern, w.Code, w.Body)
			}
		}
	}
	for _, tc := range []struct {
		method, path string
		status       int
	}{
		{http.MethodPost, "/v1/payments/retention-offer", 405},
		{http.MethodPost, "/v1/payments/checkout-session", 404},
		{http.MethodPost, "/v1/stripe/webhook", 404},
		{http.MethodPost, "/v1/payments/customer-portal", 404},
		{http.MethodPost, "/v1/payments/upgrade-subscription", 404},
		{http.MethodDelete, "/v1/payments/subscription", 404},
		{http.MethodPost, "/v1/payments/play/purchases", 404},
		{http.MethodGet, "/v2/payments/plans", 404},
	} {
		if w := serve(t, h, tc.method, tc.path, owner); w.Code != tc.status {
			t.Errorf("%s %s: got %d, want %d", tc.method, tc.path, w.Code, tc.status)
		}
	}
}

func TestYearlyQueryReturnsFastAPIValidation(t *testing.T) {
	h := apitest.Open(t, payments.Unit(payments.Ports{}), apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
	}).Handler()
	w := serve(t, h, http.MethodGet, "/v1/payments/yearly-switch?preview=maybe&first_year_offer=", owner)
	want := `{"detail":[{"type":"bool_parsing","loc":["query","preview"],"msg":"Input should be a valid boolean, unable to interpret input","input":"maybe"},{"type":"bool_parsing","loc":["query","first_year_offer"],"msg":"Input should be a valid boolean, unable to interpret input","input":""}]}`
	if w.Code != 422 || strings.TrimSpace(w.Body.String()) != want {
		t.Fatalf("validation: %d %s", w.Code, w.Body)
	}
}

func TestPythonEffectsExcludeAllSevenGETsFromReadOnlyMount(t *testing.T) {
	routes := payments.Unit(payments.Ports{}).Routes
	if len(routes) != 7 {
		t.Fatalf("got %d routes, want 7", len(routes))
	}
	for _, route := range routes {
		if route.Method != http.MethodGet || route.Policy.Effect != apix.EffectMutation {
			t.Errorf("%s %s has effect %v, want GET with mutation policy", route.Method, route.Pattern, route.Policy.Effect)
		}
	}
}

func TestReferralEnvironmentFollowsPublicHost(t *testing.T) {
	for _, tc := range []struct{ base, want string }{
		{"", "prod"},
		{"https://API.OMIAPI.COM:443/path", "dev"},
		{"https://api.omiapi.com.example.org", "prod"},
		{"https://omi.me/api.omiapi.com", "prod"},
	} {
		h := apitest.Open(t, payments.Unit(payments.Ports{Config: payments.Config{
			ReferralSecret: fixtureSecret, ReferralBase: tc.base,
		}}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
		redirect := serve(t, h, http.MethodGet, "/r/"+referralCode, "")
		if got := redirect.Header().Get("Location"); got != "https://app.omi.me/login?referral="+referralCode+"&environment="+tc.want {
			t.Errorf("base %q redirected to %q, want environment %s", tc.base, got, tc.want)
		}
	}
}
