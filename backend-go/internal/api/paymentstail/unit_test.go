package paymentstail_test

import (
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestRoutePolicies(t *testing.T) {
	u := paymentstail.Unit(paymentstail.Ports{})
	if len(u.Routes) != 39 {
		t.Fatalf("routes %d", len(u.Routes))
	}
	apitest.CheckPolicies(t, u)
}

func TestValidation(t *testing.T) {
	h := apitest.Open(t, paymentstail.Unit(paymentstail.Ports{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for _, tc := range []struct{ method, path, body, key string }{
		{"GET", "/v1/payments/success", "", "session_id"},
		{"POST", "/v1/payments/checkout-session", "{}", "price_id"},
		{"POST", "/v1/payments/checkout-session", `{"price_id":"x","trial_days":31}`, "trial_days"},
		{"POST", "/v1/payments/checkout-session", `{"price_id":"x","currency":"42!"}`, "currency"},
		{"POST", "/v1/payments/upgrade-subscription", `{"price_id":null}`, "price_id"},
		{"POST", "/v1/payments/redeem-code", `{"code":""}`, "code"},
		{"POST", "/v1/payments/prepaid-code/redeem", `{"code":"` + strings.Repeat("a", 65) + `"}`, "code"},
		{"POST", "/v1/payments/payment-issue/monthly-switch", `{"price_id":"x","expected_amount":0}`, "expected_amount"},
		{"POST", "/v1/payments/play/purchases", `{"purchase_token":"x"}`, "product_id"},
		{"POST", "/v1/payments/play/purchases", `{"purchase_token":"` + strings.Repeat("x", 4097) + `"}`, "purchase_token"},
		{"POST", "/v1/paypal/payment-details", `{"email":"x"}`, "paypalme_url"},
		{"POST", "/v1/payment-methods/default", `{"method":1}`, "method"},
		{"POST", "/v1/users/me/referral/claim", "{}", "code"},
		{"POST", "/v2/users/me/referral/campaign/attribution", "{}", "code"},
		{"POST", "/v1/payments/cancel-flow-offer", `{"reason":false}`, "reason"},
		{"DELETE", "/v1/payments/subscription", "{", "json_invalid"},
		{"POST", "/v1/payments/onboarding-paywall-tests?assign=neither", "", "assign"},
		{"GET", "/v2/payments/plans?trigger=bad", "", "trigger"},
	} {
		t.Run(tc.key, func(t *testing.T) {
			req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
			req.Header.Set("Authorization", apitest.Bearer("owner"))
			w := httptest.NewRecorder()
			h.ServeHTTP(w, req)
			if w.Code != 422 || !strings.Contains(w.Body.String(), tc.key) {
				t.Fatalf("%d %s", w.Code, w.Body)
			}
		})
	}
}

func TestAuthority(t *testing.T) {
	u := paymentstail.Unit(paymentstail.Ports{})
	h := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for _, r := range u.Routes {
		if r.Policy.Auth[0].String() == "none" {
			continue
		}
		req := httptest.NewRequestWithContext(t.Context(), r.Method, r.Pattern, nil)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		if w.Code < 400 || w.Code == 500 || w.Code == 404 {
			t.Errorf("%s %s: %d", r.Method, r.Pattern, w.Code)
		}
	}
}

func TestFreePlanAliases(t *testing.T) {
	for _, plan := range []string{"", "basic", "free", "unlimited_v2", "unknown"} {
		a := paymentstail.Account{Exists: true, Plan: plan}
		want := plan == "" || plan == "basic" || plan == "free"
		if a.Free() != want || a.Fresh() != want {
			t.Errorf("plan %q: Free=%v Fresh=%v, want %v", plan, a.Free(), a.Fresh(), want)
		}
	}
}
