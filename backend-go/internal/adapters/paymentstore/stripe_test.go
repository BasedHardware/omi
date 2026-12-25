package paymentstore_test

import (
	"bufio"
	"context"
	"encoding/base64"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	month = `{"id":"price_fixture_month","currency":"usd","active":true,"unit_amount":2999,"recurring":{"interval":"month","interval_count":1}}`
	year  = `{"id":"price_fixture_year","currency":"usd","active":true,"unit_amount":26991,"recurring":{"interval":"year","interval_count":1}}`
)

func stripeFixture(t *testing.T, responder func(*http.Request) string) *httptest.Server {
	t.Helper()
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.Method != http.MethodGet && (req.Method != http.MethodPost || req.URL.Path != "/v1/invoices/create_preview") {
			t.Errorf("unexpected provider mutation %s %s", req.Method, req.URL.Path)
			http.Error(w, "unexpected request", http.StatusInternalServerError)
			return
		}
		if req.Header.Get("Stripe-Version") != "2024-11-20.acacia" {
			t.Error("Stripe API version drift")
		}
		if body := responder(req); body != "" {
			w.Header().Set("Content-Type", "application/json")
			if _, err := io.WriteString(w, body); err != nil {
				t.Error(err)
			}
			return
		}
		t.Errorf("unexpected provider request %s %s", req.Method, req.URL.RequestURI())
		http.Error(w, "unexpected request", http.StatusInternalServerError)
	}))
	t.Cleanup(provider.Close)
	return provider
}

func TestAvailablePlansLocalizesFromSharedReadOnlyPriceCache(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	priceID := redistest.Unique(t, "price_fixture_month_")
	month := strings.Replace(month, "price_fixture_month", priceID, 1)
	provider := stripeFixture(t, func(req *http.Request) string {
		if req.URL.Path == "/v1/prices/"+priceID && req.URL.RawQuery == "" {
			return month
		}
		if req.URL.Path == "/v1/prices/price_fixture_year" {
			if req.URL.Query().Get("expand[0]") == "currency_options" {
				return withJPY(year, 27000)
			}
			return year
		}
		return ""
	})
	stripe, err := paymentstore.NewStripe(provider.URL, "fixture-key", redis, clock.Fixed{T: now})
	if err != nil {
		t.Fatal(err)
	}
	cacheKey := func(id string) string {
		return "cache:" + base64.StdEncoding.EncodeToString([]byte("stripe_price_currency_options:"+id))
	}
	ctx := t.Context()
	fixture := withJPY(month, 3000)
	if err := redis.SetEX(ctx, cacheKey(priceID), fixture, time.Minute); err != nil {
		t.Fatal(err)
	}
	config := payments.Config{Prices: map[string]payments.PriceIDs{"unlimited_v2": {Monthly: priceID, Annual: "price_fixture_year"}},
		CurrencyMode: "android", LocalAmounts: payments.ParseLocalAmounts(`{"countries":{"JP":"jpy"},"currencies":{"jpy":{"monthly":3000,"annual":27000}}}`)}
	h := handler(t, bench, now, stripe, config)
	got := serve(t, h, "/v1/payments/available-plans", map[string]string{"X-App-Platform": "android", "X-Omi-Storefront-Region": "JP"})
	if got.Code != 200 || !strings.Contains(got.Body.String(), `"price_string":"¥3,000/mo"`) ||
		!strings.Contains(got.Body.String(), `"price_string":"¥2,250/mo"`) || !strings.Contains(got.Body.String(), `"billing_total":"¥27,000"`) {
		t.Fatalf("localized catalog: %d %s", got.Code, got.Body)
	}
	if _, found, err := redis.Get(ctx, cacheKey("price_fixture_year")); err != nil || found {
		t.Fatalf("GET wrote missing cache entry or cache unavailable: found=%v err=%v", found, err)
	}
	if got, found, err := redis.Get(ctx, cacheKey(priceID)); err != nil || !found || got != fixture {
		t.Fatalf("GET changed cache entry: found=%v err=%v value=%s", found, err, got)
	}
	if bench.Exists(t, "users/"+owner) {
		t.Fatal("catalog provisioned a default subscription")
	}
}

func withJPY(price string, amount int) string {
	return fmt.Sprintf(`%s,"currency_options":{"jpy":{"unit_amount":%d}}}`, strings.TrimSuffix(price, "}"), amount)
}

type flagSnapshot struct{ rules []paymentstore.FlagRule }

func (s flagSnapshot) Snapshot(_ context.Context, _ apix.Call) []paymentstore.FlagRule {
	return s.rules
}

func TestYearlyPreviewAndRetentionUseOnlyProviderReads(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	billUser := "users/" + owner
	seed(t, bench, billUser, map[string]any{"subscription": map[string]any{
		"plan": "unlimited_v2", "stripe_subscription_id": "sub_fixture", "current_period_end": now.Add(time.Hour).Unix(),
	}})
	before := updateTime(t, bench, billUser)
	renewal := now.AddDate(1, 0, 0).Unix()
	provider := stripeFixture(t, func(req *http.Request) string {
		switch req.URL.Path {
		case "/v1/subscriptions/sub_fixture":
			return fmt.Sprintf(`{"id":"sub_fixture","customer":"cus_fixture","status":"active","currency":"usd","start_date":%d,"current_period_start":%d,"items":{"data":[{"id":"si_fixture","price":%s}]}}`, now.Unix(), now.Unix(), month)
		case "/v1/prices/price_fixture_year":
			return year
		case "/v1/customers/cus_fixture":
			return `{"id":"cus_fixture","object":"customer","metadata":{"omi_retention_offer_subscription":"sub_fixture"}}`
		case "/v1/invoices/create_preview":
			if err := req.ParseForm(); err != nil {
				t.Error(err)
			}
			requirePreview(t, req, now)
			return fmt.Sprintf(`{"currency":"usd","amount_due":25400,"lines":{"data":[{"proration":true,"period":{"end":%d}},{"period":{"end":%d}}]}}`, renewal+1, renewal)
		default:
			return ""
		}
	})
	stripe, err := paymentstore.NewStripe(provider.URL, "fixture-key", nil, clock.Fixed{T: now})
	if err != nil {
		t.Fatal(err)
	}
	config := payments.Config{Prices: map[string]payments.PriceIDs{"unlimited_v2": {Monthly: "price_fixture_month", Annual: "price_fixture_year"}}}
	h := handler(t, bench, now, stripe, config)
	requireJSON(t, serve(t, h, "/v1/payments/yearly-switch?preview=t", nil), 200, map[string]any{
		"eligible": true, "amount_due_today": float64(25400), "renews_at": float64(renewal), "first_billing_period": true,
		"savings_amount": float64(8997), "first_year_amount": nil, "experiment_arm": nil,
	})
	requireJSON(t, serve(t, h, "/v1/payments/retention-offer", nil), 200, map[string]any{
		"eligible": true, "regular_amount": float64(2999), "discounted_amount": float64(1499), "duration_months": float64(3),
	})
	if !updateTime(t, bench, billUser).Equal(before) {
		t.Fatal("an offer read changed the subscription")
	}
}

func requirePreview(t *testing.T, req *http.Request, now time.Time) {
	t.Helper()
	if req.Method != http.MethodPost {
		t.Errorf("preview used %s", req.Method)
	}
	for key, want := range map[string]string{
		"customer": "cus_fixture", "subscription": "sub_fixture",
		"subscription_details[items][0][id]":       "si_fixture",
		"subscription_details[items][0][price]":    "price_fixture_year",
		"subscription_details[proration_behavior]": "always_invoice",
		"subscription_details[proration_date]":     fmt.Sprint(now.Unix()),
	} {
		if got := req.PostForm.Get(key); got != want {
			t.Errorf("preview %s = %q, want %q", key, got, want)
		}
	}
}

func TestYearlyFlagArmUsesPersistedCohortHash(t *testing.T) {
	flags := flagSnapshot{rules: []paymentstore.FlagRule{{Key: "yearly-switch-price-test", Active: true, Rollout: 100}}}
	access := paymentstore.NewAccess(nil, flags)
	for uid, want := range map[string]string{
		"uid-switch-1": "control", "uid-switch-2": "first_year_199", "uid-switch-0": "holdout",
	} {
		call := apitest.CallForTest(t, uid)
		if got := access.YearlyArm(t.Context(), call); got != want {
			t.Errorf("%s: got %s, want %s", uid, got, want)
		}
	}
}

func TestExpandedStripePriceReadsACacheMissOnce(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	addr := os.Getenv(redistest.AddrEnv)
	host, _, err := net.SplitHostPort(addr)
	if ip := net.ParseIP(host); err != nil || (host != "localhost" && (ip == nil || !ip.IsLoopback())) {
		t.Fatal("the Redis monitor needs a loopback test server")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	conn, err := (&net.Dialer{}).DialContext(ctx, "tcp", addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := conn.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	deadline, _ := ctx.Deadline()
	if deadlineErr := conn.SetDeadline(deadline); deadlineErr != nil {
		t.Fatal(deadlineErr)
	}
	reader := bufio.NewReader(conn)
	command := func(line string) {
		t.Helper()
		if _, writeErr := fmt.Fprint(conn, line+"\r\n"); writeErr != nil {
			t.Fatal(writeErr)
		}
		if ack, readErr := reader.ReadString('\n'); readErr != nil || !strings.HasPrefix(ack, "+OK") {
			t.Fatal("Redis refused the monitor setup", readErr)
		}
	}
	if password := os.Getenv(redistest.PasswordEnv); password != "" {
		command(fmt.Sprintf("AUTH %q", password))
	}
	command("MONITOR")
	priceID := redistest.Unique(t, "price_fixture_")
	key := "cache:" + base64.StdEncoding.EncodeToString([]byte("stripe_price_currency_options:"+priceID))
	provider := stripeFixture(t, func(req *http.Request) string {
		if req.URL.Path == "/v1/prices/"+priceID && req.URL.Query().Get("expand[0]") == "currency_options" {
			return strings.Replace(withJPY(month, 3000), "price_fixture_month", priceID, 1)
		}
		return ""
	})
	stripe, err := paymentstore.NewStripe(provider.URL, "fixture-key", redis, clock.Fixed{})
	if err != nil {
		t.Fatal(err)
	}
	price, err := stripe.PriceOptions(ctx, apitest.CallForTest(t, owner), priceID, true)
	if err != nil || price.ID != priceID {
		t.Fatalf("price fallback = %q, %v", price.ID, err)
	}

	// Use a second unique GET as the end of the stream for this request.
	end := redistest.Unique(t, "monitor_end_")
	if _, _, err := redis.Get(ctx, end); err != nil {
		t.Fatal(err)
	}
	gets := 0
	for {
		line, err := reader.ReadString('\n')
		if err != nil {
			t.Fatal(err)
		}
		_, entry, _ := strings.Cut(line, "] ")
		verb, argument, _ := strings.Cut(strings.TrimSpace(entry), " ")
		if !strings.EqualFold(verb, `"GET"`) {
			continue
		}
		if argument == fmt.Sprintf("%q", end) {
			break
		}
		if argument == fmt.Sprintf("%q", key) {
			gets++
		}
	}
	if gets != 1 {
		t.Errorf("expanded price cache looked up %d times, want one", gets)
	}
}

func TestStagedStripeOnlyAcceptsLoopback(t *testing.T) {
	if _, err := paymentstore.NewStripe("https://api.stripe.com", "", nil, clock.Fixed{}); err == nil {
		t.Fatal("live origin accepted")
	}
}

func TestOfferReadsRequireConsistentRecords(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	const user = "users/" + owner
	seed(t, bench, user, map[string]any{"stripe_customer_id": "cus_fixture", "subscription": map[string]any{"plan": "unlimited_v2", "stripe_subscription_id": "sub_fixture"}})
	before := updateTime(t, bench, user)
	const customer = `{"object":"customer","id":"cus_fixture","metadata":{}}`
	const sub = `{"id":"sub_fixture","customer":"cus_fixture","status":"active","currency":"usd","metadata":{},"items":{"data":[{"id":"si_fixture","price":` + month + `}]}}`
	for _, tc := range []struct {
		name, subscription, customer string
		all                          bool
	}{
		{"cancel claim", sub, strings.Replace(customer, "{}", `{"omi_cancel_offer_subscription":"sub_old"}`, 1), false},
		{"cancel applied", strings.Replace(sub, "{}", `{"omi_cancel_offer_applied":"1"}`, 1), customer, false},
		{"deleted", sub, strings.Replace(customer, `"metadata"`, `"deleted":true,"metadata"`, 1), false},
		{"missing metadata", sub, strings.Replace(customer, "{}", "null", 1), false},
		{"missing object", sub, `{"id":"cus_fixture","metadata":{}}`, false},
		{"customer response", sub, strings.Replace(customer, "cus_fixture", "cus_other", 1), false},
		{"subscription response", strings.Replace(sub, "sub_fixture", "sub_other", 1), "", true},
		{"stored customer", strings.Replace(sub, "cus_fixture", "cus_other", 1), "", true},
		{"quantity overflow", strings.Replace(strings.Replace(sub, "2999", "9223372036854775807", 1), `"price":`, `"quantity":2,"price":`, 1), customer, false},
		{"negative price", strings.Replace(sub, "2999", "-1", 1), customer, false},
		{"null price", strings.Replace(sub, "2999", "null", 1), customer, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			provider := stripeFixture(t, func(r *http.Request) string {
				switch r.URL.Path {
				case "/v1/subscriptions/sub_fixture":
					return tc.subscription
				case "/v1/customers/cus_fixture":
					return tc.customer
				case "/v1/prices/price_fixture_year":
					return year
				}
				return ""
			})
			stripe, err := paymentstore.NewStripe(provider.URL, "fixture", nil, clock.Fixed{T: now})
			if err != nil {
				t.Fatal(err)
			}
			config := payments.Config{Prices: map[string]payments.PriceIDs{"unlimited_v2": {Monthly: "price_fixture_month", Annual: "price_fixture_year"}}}
			h := handler(t, bench, now, stripe, config)
			if tc.all {
				requireJSON(t, serve(t, h, "/v1/payments/available-plans", nil), 503, map[string]any{"detail": "Could not verify your billing currency. Please try again."})
			}
			if tc.all {
				requireJSON(t, serve(t, h, "/v1/payments/yearly-switch?preview=true", nil), 200, map[string]any{"eligible": false, "reason": "unavailable", "amount_due_today": nil})
			}
			requireJSON(t, serve(t, h, "/v1/payments/retention-offer", nil), 200, map[string]any{"eligible": false, "regular_amount": nil, "discounted_amount": nil, "currency": nil})
		})
	}
	if !updateTime(t, bench, user).Equal(before) {
		t.Fatal("offer changed owner")
	}
}

func TestYearlyQuoteRejectsInvalidAmountsAndMissingReferences(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	seed(t, bench, "users/"+owner, map[string]any{"subscription": map[string]any{"plan": "unlimited_v2", "stripe_subscription_id": "sub_fixture"}})
	const sub = `{"id":"sub_fixture","customer":"cus_fixture","status":"active","currency":"usd","items":{"data":[{"id":"si_fixture","price":` + month + `}]}}`
	for _, tc := range []struct{ name, subscription, invoice string }{
		{"overflow", strings.Replace(sub, "2999", "9223372036854775807", 1), ""},
		{"missing item", strings.Replace(sub, "si_fixture", "", 1), ""},
		{"missing customer", strings.Replace(sub, "cus_fixture", "", 1), ""},
		{"negative due", sub, `{"currency":"usd","amount_due":-1,"lines":{"data":[{"period":{"end":1900000000}}]}}`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			provider := stripeFixture(t, func(r *http.Request) string {
				switch r.URL.Path {
				case "/v1/subscriptions/sub_fixture":
					return tc.subscription
				case "/v1/prices/price_fixture_year":
					return year
				case "/v1/invoices/create_preview":
					return tc.invoice
				}
				return ""
			})
			stripe, err := paymentstore.NewStripe(provider.URL, "fixture", nil, clock.Fixed{T: now})
			if err != nil {
				t.Fatal(err)
			}
			config := payments.Config{Prices: map[string]payments.PriceIDs{"unlimited_v2": {Monthly: "price_fixture_month", Annual: "price_fixture_year"}}}
			h := handler(t, bench, now, stripe, config)
			requireJSON(t, serve(t, h, "/v1/payments/yearly-switch?preview=true", nil), 200, map[string]any{"eligible": false, "reason": "unavailable", "amount_due_today": nil})
		})
	}
}

func TestCatalogRejectsDifferentPrice(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	provider := stripeFixture(t, func(*http.Request) string { return month })
	stripe, err := paymentstore.NewStripe(provider.URL, "fixture", nil, clock.Fixed{T: now})
	if err != nil {
		t.Fatal(err)
	}
	config := payments.Config{Prices: map[string]payments.PriceIDs{"unlimited_v2": {Monthly: "price_other"}}}
	h := handler(t, bench, now, stripe, config)
	requireJSON(t, serve(t, h, "/v1/payments/available-plans", nil), 500, map[string]any{"detail": "No plans are available in your billing currency. Please contact support."})
	if _, err := stripe.PriceOptions(t.Context(), apitest.CallForTest(t, owner), "price_other", false); err == nil {
		t.Error("accepted different expanded price")
	}
}

func TestCatalogCancellationAndResubscription(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	provider := stripeFixture(t, func(r *http.Request) string {
		switch r.URL.Path {
		case "/v1/subscriptions/sub_fixture":
			return `{"id":"sub_fixture","customer":"cus_fixture","currency":"usd","items":{"data":[{"price":` + month + `}]}}`
		case "/v1/subscription_schedules":
			return `{"data":[{"status":"active","phases":[{},{"items":[{"price":"price_fixture_year"}]}]}]}`
		case "/v1/prices/price_fixture_month":
			return month
		case "/v1/prices/price_fixture_year":
			return year
		}
		return ""
	})
	stripe, err := paymentstore.NewStripe(provider.URL, "fixture", nil, clock.Fixed{T: now})
	if err != nil {
		t.Fatal(err)
	}
	config := payments.Config{Prices: map[string]payments.PriceIDs{"unlimited_v2": {Monthly: "price_fixture_month", Annual: "price_fixture_year"}}}
	h := handler(t, bench, now, stripe, config)
	for _, tc := range []struct {
		name, renewalID                       string
		storedCancel, projectedCancel, active bool
	}{
		{"cancel", "sub_fixture", false, true, false},
		{"resume", "sub_fixture", true, false, true},
		{"replacement", "sub_old", false, true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			seed(t, bench, "users/"+owner, map[string]any{
				"subscription":         map[string]any{"plan": "unlimited_v2", "stripe_subscription_id": "sub_fixture", "current_period_end": now.Add(time.Hour).Unix(), "cancel_at_period_end": tc.storedCancel},
				"stripe_renewal_state": map[string]any{"subscription_id": tc.renewalID, "cancel_at_period_end": tc.projectedCancel},
			})
			w := serve(t, h, "/v1/payments/available-plans", nil)
			if w.Code != 200 || strings.Count(w.Body.String(), fmt.Sprintf(`"is_active":%t`, tc.active)) != 2 {
				t.Fatalf("current and scheduled prices should both have is_active=%t: %d %s", tc.active, w.Code, w.Body)
			}
		})
	}
}
