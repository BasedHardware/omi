package paymentstailstore_test

import (
	"context"
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	tail "github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const uid = "tail-fixture"
const connectPayload = `{"type":"account.updated","data":{"object":{"metadata":{"uid":"tail-fixture"},"charges_enabled":true,"details_submitted":true}}}`

type gate struct{ docs *docstore.Store }

func (g gate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	m, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: m != nil, Status: m["wipe_status"]}, err
}

type suite struct {
	b     docstoretest.Bench
	store *paymentstailstore.Store
	h     http.Handler
	f     *providers
}

func setup(t *testing.T) suite {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	b := docstoretest.Open(t)
	clk := clock.Fixed{T: time.Unix(1800000000, 0)}
	s := &paymentstailstore.Store{Docs: b.Store, Redis: redis, Clock: clk}
	f := &providers{
		flags: tail.Flags{TrialEligible: true,
			NewAccount: true,
			Prepaid:    true,
			Owner:      true,
			Storefront: true,
			Campaign:   true,
			Ready:      true,
			Currency:   "usd",
			TrialTerms: "yearly_only",
			Placement:  "signup",
			Decline:    "long_trial"},
	}
	p := tail.Ports{
		Store:             s,
		Ledger:            s,
		Clock:             clk,
		Stripe:            f,
		Play:              f,
		Campaign:          f,
		Access:            f,
		PlayManagementURL: "https://play.google.com/store/account/subscriptions?sku=custom_plan&package=org.example.app",
		Catalog:           f,
		Notify:            f,
		Reminders:         s,
		Prices:            map[string]bool{"price_1": true, "price_2": true},
		OwnerPrice:        "price_1",
		ReferralSecret:    "fixture-referral-secret-0123456789",
	}
	h := apitest.Open(t, tail.Unit(p), apitest.Deps{Gate: gate{b.Store}, Limiter: apitest.Unlimited{}, Clock: clk}).Handler()
	return suite{b, s, h, f}
}

func (s suite) seed(t *testing.T, paid bool) {
	t.Helper()
	r := map[string]any{"subscription": map[string]any{"plan": "basic"}}
	if paid {
		r["subscription"] = map[string]any{"stripe_subscription_id": "sub_1", "plan": "unlimited_v2", "current_period_end": 1900000000}
		r["stripe_customer_id"] = "cus_1"
		r["stripe_account_id"] = "acct_1"
	}
	if _, err := s.b.Raw.Doc("users/"+uid).Set(t.Context(), r); err != nil {
		t.Fatal(err)
	}
}

type example struct{ method, path, body, want string }

// Named indexes into the route fixtures used by the adversarial cases.
const (
	checkoutCase     = 0
	stripeEventCase  = 3
	connectEventCase = 4
	connectCase      = 5
	paypalSaveCase   = 10
	paypalGetCase    = 11
	methodsCase      = 16
	setMethodCase    = 17
	referralCase     = 20
	shopifyCase      = 24
	retentionCase    = 25
	startCase        = 28
	declineCase      = 29
	sweepCase        = 30
	monthlyCase      = 31
	promoCase        = 32
	prepaidCase      = 33
	purchaseCase     = 35
	rtdnCase         = 36
	reconcileCase    = 37
	onboardingCase   = 38
)

func examples() []example {
	return []example{
		{"POST", "/v1/payments/checkout-session", `{"price_id":"price_1"}`, `price_1`},
		{"POST", "/v1/payments/upgrade-subscription", `{"price_id":"price_2"}`, `upgraded`},
		{"DELETE", "/v1/payments/subscription", ``, `cancelled`},
		{"POST", "/v1/stripe/webhook", `{"id":"evt_1","type":"invoice.paid","data":{"object":{"id":"in_1"}}}`, `success`},
		{"POST", "/v1/stripe/connect/webhook", connectPayload, `success`},
		{"POST", "/v1/stripe/connect-accounts?country=US", ``, `acct_1`},
		{"GET", "/v1/stripe/supported-countries", ``, `United States`},
		{"GET", "/v1/stripe/onboarded", ``, `true`},
		{"POST", "/v1/stripe/refresh/acct_1", ``, `link.invalid`},
		{"GET", "/v1/stripe/return/acct_1", ``, `Stripe Account Setup`},
		{"POST", "/v1/paypal/payment-details", `{"email":"Foo@EXAMPLE.COM","paypalme_url":"PayPal.Me/FOO"}`, `success`},
		{"GET", "/v1/paypal/payment-details", ``, `paypal.me/foo`},
		{"GET", "/v1/payments/success?session_id=abc", ``, `Payment Successful`},
		{"GET", "/v1/payments/cancel", ``, `Payment Cancelled`},
		{"POST", "/v1/payments/customer-portal", ``, `portal.invalid`},
		{"GET", "/v1/payments/portal-return", ``, `Settings Updated`},
		{"GET", "/v1/payment-methods/status", ``, `connected`},
		{"POST", "/v1/payment-methods/default", `{"method":"stripe"}`, `success`},
		{"GET", "/v1/apps/app/subscription", ``, `"has_cancellable_subscription":true`},
		{"DELETE", "/v1/apps/app/subscription", ``, `"cancel_at_period_end":true`},
		{"POST", "/v1/users/me/referral/claim", `{"code":"ref1.dWlkLXRlc3QtcGF5bWVudHM.f9JJsCRbaMqUYvI94gUvzPbr7X2O8MKf_oWCmBT-xxk"}`, `"claimed":true`},
		{"GET", "/v2/users/me/referral/campaign", ``, `"qualified_purchases":2`},
		{"POST", "/v2/users/me/referral/campaign/claim", ``, `"claimed_months":2`},
		{"POST", "/v2/users/me/referral/campaign/attribution", `{"code":"ref2.test"}`, `shop.invalid`},
		{"POST", "/v2/referrals/shopify/webhook", `{}`, `settled`},
		{"POST", "/v1/payments/retention-offer", ``, `"percent_off":20`},
		{"GET", "/v1/payments/cancel-flow-offer", ``, `cancel-flow-offer`},
		{"POST", "/v1/payments/cancel-flow-offer", ``, `"arm":"offer"`},
		{"POST", "/v1/payments/new-owner-offer/start", ``, `"state":"open"`},
		{"POST", "/v1/payments/paywall-decline-offer", ``, `"trial_days":30`},
		{"POST", "/v1/payments/new-owner-offer/last-call-sweep", ``, `"sent":1`},
		{"POST", "/v1/payments/payment-issue/monthly-switch", `{"price_id":"price_1","expected_amount":100}`, `switched`},
		{"POST", "/v1/payments/redeem-code", `{"code":" save "}`, `applied`},
		{"POST", "/v1/payments/prepaid-code/redeem", `{"code":"prepaid"}`, `redeemed`},
		{"GET", "/v2/payments/plans", ``, `"schema_version":2`},
		{"POST", "/v1/payments/play/purchases", `{"purchase_token":"t","product_id":"pro"}`, `active`},
		{"POST", "/v2/internal/play-billing/rtdn", `{"message":{"data":"e30="}}`, `"status":"test"`},
		{"POST", "/v2/internal/play-billing/reconcile", ``, `"checked":2`},
		{"POST", "/v1/payments/onboarding-paywall-tests", ``, `yearly_only`},
	}
}

func (s suite) request(t *testing.T, x example, auth, sig string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), x.method, x.path, strings.NewReader(x.body))
	r.Header.Set("Authorization", auth)
	r.Header.Set("Stripe-Signature", sig)
	r.Header.Set("X-Shopify-Hmac-Sha256", sig)
	w := httptest.NewRecorder()
	s.h.ServeHTTP(w, r)
	return w
}

func (s suite) check(t *testing.T, x example, status int) string {
	t.Helper()
	auth := apitest.Bearer(uid)
	if strings.Contains(x.path, "/internal/") || strings.HasSuffix(x.path, "sweep") {
		auth = "Bearer " + apitest.TestOIDCIdentity
	}
	w := s.request(t, x, auth, "fixture")
	if w.Code != status || !strings.Contains(w.Body.String(), x.want) {
		t.Fatalf("%s got %d %s, want %d containing %s", x.path, w.Code, w.Body, status, x.want)
	}
	return w.Body.String()
}

func TestInventory(t *testing.T) {
	existing := payments.Unit(payments.Ports{})
	unit := tail.Unit(tail.Ports{})
	if len(existing.Routes) != 7 || len(unit.Routes) != len(examples()) {
		t.Fatal("route count changed")
	}
	seen := map[string]bool{}
	for _, r := range append(existing.Routes, unit.Routes...) {
		key := r.Method + " " + r.Pattern
		if seen[key] {
			t.Fatal("collision: " + key)
		}
		seen[key] = true
	}
	for _, x := range examples() {
		path, _, _ := strings.Cut(x.path, "?")
		path = strings.ReplaceAll(path, "acct_1", "{account_id}")
		path = strings.ReplaceAll(path, "/apps/app/", "/apps/{app_id}/")
		key := x.method + " " + path
		if !seen[key] {
			t.Fatal("unknown or repeated example " + key)
		}
		delete(seen, key)
	}
}

func TestRoutes(t *testing.T) {
	s := setup(t)
	for i, x := range examples() {
		t.Run(x.method+x.path, func(t *testing.T) {
			switch i {
			case connectCase, referralCase, startCase, declineCase, sweepCase, prepaidCase, onboardingCase:
				s.seed(t, false)
			default:
				s.seed(t, true)
			}
			switch i {
			case paypalGetCase:
				s.check(t, examples()[paypalSaveCase], 200)
			case declineCase, sweepCase:
				ref := s.b.Raw.Doc("new_owner_offers/" + uid)
				if _, err := ref.Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
				if i == sweepCase {
					s.due(t)
				}
			case rtdnCase:
				x.body = pushBody(t)
			}
			s.check(t, x, 200)
		})
	}
}

func TestDeletion(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	s.b.Mark(t, uid, map[string]any{"wipe_status": "wipe_in_progress"})
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	if err := s.store.Save(t.Context(), c, tail.Change{Default: "paypal"}); err == nil {
		t.Fatal("store accepted marker")
	}
	for _, i := range []int{checkoutCase, stripeEventCase, connectEventCase, paypalSaveCase, setMethodCase, referralCase, shopifyCase, retentionCase, startCase, monthlyCase, promoCase, purchaseCase} {
		x := examples()[i]
		x.want = ""
		s.check(t, x, 403)
	}
	if s.f.webhook.Load() != 0 || s.f.promo.Load() != 0 {
		t.Fatal("effect after deletion")
	}
}

func pushBody(t *testing.T) string {
	t.Helper()
	data := base64.StdEncoding.EncodeToString([]byte(`{"testNotification":"` + redistest.Unique(t, "event") + `"}`))
	return `{"message":{"data":"` + data + `"}}`
}

func TestReplay(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	for _, i := range []int{stripeEventCase, connectEventCase, shopifyCase, retentionCase, monthlyCase, promoCase, prepaidCase, rtdnCase} {
		x := examples()[i]
		if i == prepaidCase {
			s.seed(t, false)
		}
		if i == rtdnCase {
			x.body = pushBody(t)
		}
		a := s.check(t, x, 200)
		if b := s.check(t, x, 200); a != b {
			t.Fatalf("changed replay %s %s", a, b)
		}
	}
	f := s.f
	if f.webhook.Load() != 1 || f.shop.Load() != 1 || f.retain.Load() != 1 || f.monthly.Load() != 1 || f.promo.Load() != 1 || f.prepay.Load() != 1 || f.notice.Load() != 1 {
		t.Fatal("duplicate effect")
	}
	s.seed(t, false)
	x := examples()[startCase]
	initial := s.check(t, x, 200)
	if initial != s.check(t, x, 200) {
		t.Fatal("window moved")
	}
	x = examples()[referralCase]
	s.check(t, x, 200)
	x.want = `"claimed":false`
	s.check(t, x, 200)
}

func TestBoundaries(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	for _, i := range []int{stripeEventCase, connectEventCase, shopifyCase, sweepCase, rtdnCase, reconcileCase} {
		x := examples()[i]
		if w := s.request(t, x, "Bearer invalid", "bad"); w.Code < 400 || w.Code >= 500 {
			t.Fatalf("unauthenticated %s: %d", x.path, w.Code)
		}
	}
	s.f.failFirst = true
	x := examples()[stripeEventCase]
	x.want = "unavailable"
	s.check(t, x, 503)
	s.check(t, examples()[stripeEventCase], 200)
	s.check(t, examples()[stripeEventCase], 200)
	if s.f.webhook.Load() != 2 {
		t.Fatal("failed delivery acknowledged or duplicate")
	}
	s.f.foreign = true
	s.check(t, example{"DELETE", "/v1/apps/app/subscription", "", "Could not confirm"}, 503)
	s.check(t, example{"POST", "/v1/stripe/refresh/other", "", "Forbidden"}, 403)
	s.check(t, example{"POST", "/v1/payment-methods/default", `{"method":"invalid"}`, "Invalid method"}, 400)
	s.check(t, example{"POST", "/v1/payments/play/purchases", `{"purchase_token":"other","product_id":"pro"}`, "purchase_owned_elsewhere"}, 409)
	s.check(t, example{"POST", "/v2/internal/play-billing/rtdn", `{"message":{"data":"%%%%"}}`, "Malformed"}, 400)
	s.check(t, example{"POST", "/v2/internal/play-billing/rtdn", "{}", "Missing"}, 400)
	s.f.flags.Campaign = false
	s.check(t, example{"POST", "/v2/users/me/referral/campaign/claim", "", "campaign_disabled"}, 200)
	if s.f.claims.Load() != 0 {
		t.Fatal("disabled claim mutated")
	}
	s.f.flags.PlayClient = true
	s.check(t, example{"POST", "/v1/payments/checkout-session", `{"price_id":"abc"}`, "use_google_play"}, 409)
}

func TestLeaseAndSuccessor(t *testing.T) {
	s := setup(t)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	ctx := t.Context()
	first, err := s.store.Begin(ctx, c, "test", false)
	if err != nil {
		t.Fatal(err)
	}
	if _, e := s.store.Begin(ctx, c, "test", false); e == nil {
		t.Fatal("parallel holder")
	}
	s.store.Clock = clock.Fixed{T: s.store.Clock.Now().Add(3 * time.Minute)}
	next, err := s.store.Begin(ctx, c, "test", false)
	if err != nil {
		t.Fatal(err)
	}
	if e := s.store.Finish(ctx, c, first, []byte("bad")); e == nil {
		t.Fatal("expired lease overwrote successor")
	}
	if err = s.store.Finish(ctx, c, next, []byte("good")); err != nil {
		t.Fatal(err)
	}
	v, err := s.store.Begin(ctx, c, "test", false)
	if err != nil || string(v.Result) != "good" {
		t.Fatalf("%s %v", v.Result, err)
	}
}

func TestAssignments(t *testing.T) {
	s := setup(t)
	s.seed(t, false)
	s.check(t, example{"POST", "/v1/payments/onboarding-paywall-tests?assign=false", "", "{}"}, 200)
	s.check(t, examples()[onboardingCase], 200)
	s.f.flags.TrialTerms = "control"
	s.check(t, examples()[onboardingCase], 200)
	s.check(t, examples()[declineCase], 200)
	s.f.flags.Decline = "first_year_199"
	s.check(t, example{"POST", "/v1/payments/paywall-decline-offer", "", "new_owner_offer"}, 200)
	s.check(t, example{"POST", "/v1/payments/checkout-session", `{"price_id":"price_1","promotion_code":"new_owner_offer","trial_days":1}`, "yearly plan"}, 400)
}

func (s suite) due(t *testing.T) {
	t.Helper()
	now := s.store.Clock.Now()
	if _, err := s.b.Raw.Doc("new_owner_offers/"+uid).Set(t.Context(), map[string]any{"started_at": now.Add(-6 * 24 * time.Hour), "expires_at": now.Add(time.Hour)}); err != nil {
		t.Fatal(err)
	}
}

func TestSweep(t *testing.T) {
	s := setup(t)
	s.seed(t, false)
	s.due(t)
	s.check(t, examples()[sweepCase], 200)
	x := examples()[sweepCase]
	x.want = `"sent":0`
	s.check(t, x, 200)
	s.due(t)
	s.seed(t, true)
	s.check(t, x, 200)
	s.due(t)
	s.seed(t, false)
	s.b.Mark(t, uid, map[string]any{"wipe_status": "wipe_in_progress"})
	s.check(t, x, 200)
}
