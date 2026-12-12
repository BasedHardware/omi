package paymentstore_test

import (
	"context"
	"encoding/json"
	"errors"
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
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-test-paymentstore"

func seed(t *testing.T, b docstoretest.Bench, path string, row map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func serve(t *testing.T, h http.Handler, path string, headers map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", apitest.Bearer(owner))
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	return w
}

func requireJSON(t *testing.T, w *httptest.ResponseRecorder, status int, fields map[string]any) {
	t.Helper()
	var got map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil || w.Code != status {
		t.Fatalf("status=%d, want %d, body %s", w.Code, status, w.Body)
	}
	for k, v := range fields {
		if actual, ok := got[k]; !ok || actual != v {
			t.Errorf("%s = %v, want %v; body %s", k, actual, v, w.Body)
		}
	}
}

type markerGate struct{ docs *docstore.Store }

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func handler(t *testing.T, bench docstoretest.Bench, now time.Time, stripe *paymentstore.Stripe, config payments.Config) http.Handler {
	t.Helper()
	clk := clock.Fixed{T: now}
	store := paymentstore.New(bench.Store, clk, paymentstore.Config{RolloutStage: "local"})
	unit := payments.Unit(payments.Ports{
		Entitlements: store, Access: paymentstore.NewAccess(store, nil), Stripe: stripe, YearlyPricing: stripe,
		Clock: clk, Config: config,
	})
	return apitest.Open(t, unit, apitest.Deps{Gate: markerGate{bench.Store}, Limiter: apitest.Unlimited{}, Clock: clk}).Handler()
}

func TestMissingAndDeletingOwnersAreNeverProvisioned(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	h := handler(t, bench, now, nil, payments.Config{Markup: 1.15})
	const user = "users/" + owner
	requireJSON(t, serve(t, h, "/v1/payments/overage-info", nil), 200, map[string]any{"plan_type": "basic", "included_questions": float64(30)})
	requireJSON(t, serve(t, h, "/v1/payments/yearly-switch", nil), 200, map[string]any{"eligible": false, "reason": "no_subscription", "price_id": nil})
	requireJSON(t, serve(t, h, "/v1/payments/new-owner-offer", nil), 200, map[string]any{"state": "unavailable"})
	requireJSON(t, serve(t, h, "/v1/payments/retention-offer", nil), 200, map[string]any{"eligible": false, "regular_amount": nil})
	if bench.Exists(t, user) || bench.Exists(t, "new_owner_offers/"+owner) {
		t.Fatal("a GET provisioned a document")
	}

	bench.Mark(t, owner, map[string]any{"wipe_status": "wipe_in_progress"})
	for _, path := range []string{"available-plans", "overage-info", "yearly-switch", "new-owner-offer", "retention-offer"} {
		w := serve(t, h, "/v1/payments/"+path, nil)
		if w.Code != 403 || !strings.Contains(w.Body.String(), "account_deletion_in_progress") {
			t.Fatalf("gate %s: %d %s", path, w.Code, w.Body)
		}
	}
	store := paymentstore.New(bench.Store, clock.Fixed{T: now}, paymentstore.Config{})
	if _, _, err := store.NewOwner(t.Context(), apitest.CallForTest(t, owner)); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("adapter bypassed deletion marker: %v", err)
	}
	if bench.Exists(t, user) {
		t.Fatal("a refused request provisioned a user")
	}
}

func TestFirstWeekFlagDoesNotChangeReadsOrRewriteBillingState(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	user := "users/" + owner
	offer := "new_owner_offers/" + owner
	seed(t, bench, user, map[string]any{
		"subscription": map[string]any{"plan": "free"}, "paid_since": now.Add(-time.Hour),
		"first_week_pending_paid_start": now, "first_week_trialing": true,
	})
	seed(t, bench, offer, map[string]any{"started_at": now.Add(-time.Hour), "expires_at": now.Add(time.Hour)})
	beforeUser := updateTime(t, bench, user)
	beforeOffer := updateTime(t, bench, offer)
	config := payments.Config{
		Markup: 1.15, NewOwnerCoupon: "coupon_fixture", Prices: map[string]payments.PriceIDs{"unlimited_v2": {Annual: "price_fixture"}},
	}
	for _, flag := range []string{"unset", "true", "false"} {
		t.Run(flag, func(t *testing.T) {
			const env = "FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED"
			t.Setenv(env, flag)
			if flag == "unset" {
				if err := os.Unsetenv(env); err != nil {
					t.Fatal(err)
				}
			}
			h := handler(t, bench, now, nil, config)
			requireJSON(t, serve(t, h, "/v1/payments/overage-info", nil), 200, map[string]any{"plan_type": "basic", "included_questions": float64(30)})
			requireJSON(t, serve(t, h, "/v1/payments/new-owner-offer", nil), 200,
				map[string]any{"state": "open", "expires_at": float64(now.Add(time.Hour).Unix()), "offer_amount": float64(19900)})
			if !updateTime(t, bench, user).Equal(beforeUser) || !updateTime(t, bench, offer).Equal(beforeOffer) {
				t.Fatal("a read changed the subscription or offer window")
			}
		})
	}
}

func updateTime(t *testing.T, bench docstoretest.Bench, path string) time.Time {
	t.Helper()
	snap, err := bench.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.UpdateTime
}

func TestOverageReadsOnlyCurrentMonthAndPreservesLegacyCounters(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	prefix := "users/" + owner
	seed(t, bench, prefix, map[string]any{"subscription": map[string]any{"plan": "operator"}})
	seed(t, bench, prefix+"/llm_usage/2025-12-31", map[string]any{"desktop_chat.quota_questions": 999})
	seed(t, bench, prefix+"/llm_usage/2026-01-12", map[string]any{
		"desktop_chat":           map[string]any{"quota_questions": 400, "cost_usd": 14.5},
		"desktop_chat_realtime":  map[string]any{"call_count": 777, "quota_questions": 4},
		"chat.legacy.call_count": 888, "backend_chat.quota_questions": 150,
	})
	seed(t, bench, prefix+"/llm_usage/2026-01-13", map[string]any{"chat.legacy.call_count": 10, "desktop_chat_live.cost_usd": 1.5})
	seed(t, bench, prefix+"/llm_usage/2026-02-01", map[string]any{"desktop_chat.quota_questions": 999})
	h := handler(t, bench, now, nil, payments.Config{Markup: 1.15})
	requireJSON(t, serve(t, h, "/v1/payments/overage-info", nil), 200, map[string]any{
		"plan": "Pro", "is_overage_plan": true, "included_questions": float64(500), "included_cost_usd": nil,
		"used_questions": float64(560), "excess_questions": float64(60), "real_cost_usd": float64(16), "overage_usd": 1.9714,
		"reset_at": float64(time.Date(2026, 2, 1, 0, 0, 0, 0, time.UTC).Unix()),
	})
}

func TestBillingRecoveryIgnoresBYOKAndPlayBuildsHideYearlyOffer(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	seed(t, bench, "users/"+owner, map[string]any{
		"subscription": map[string]any{"plan": "basic"},
		"byok": map[string]any{
			"active": true, "last_seen_at": now,
			"fingerprints": map[string]any{"openai": "deployed-fingerprint"},
		},
	})
	seed(t, bench, "rollout_cohorts/"+owner, map[string]any{
		"cohorts": map[string]any{"local": map[string]any{"android-play-billing": true}},
	})
	h := handler(t, bench, now, nil, payments.Config{
		Markup: 1.15, PlayMinimum: 100, PlayKeyConfigured: true,
		ReferralSecret: "fixture-referral-secret-0123456789",
	})
	broken := map[string]string{"X-Byok-Openai": "stale-client-key"}
	requireJSON(t, serve(t, h, "/v1/payments/overage-info", broken), 200, map[string]any{"plan_type": "basic"})
	for _, path := range []string{"/v1/payments/yearly-switch", "/v1/payments/new-owner-offer", "/v1/payments/retention-offer", "/v1/users/me/referral"} {
		requireJSON(t, serve(t, h, path, broken), 403, map[string]any{"detail": "BYOK key fingerprint mismatch for provider: openai"})
	}
	requireJSON(t, serve(t, h, "/v1/payments/yearly-switch", map[string]string{"X-App-Platform": "android", "X-App-Build": "100"}), 200,
		map[string]any{"eligible": false, "reason": "use_google_play"})
	requireJSON(t, serve(t, h, "/v1/payments/yearly-switch", map[string]string{"X-App-Platform": "android", "X-App-Build": "99"}), 200,
		map[string]any{"eligible": false, "reason": "no_subscription"})
}

func TestOverageRejectsUnrepresentableTotals(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	h := handler(t, bench, now, nil, payments.Config{Markup: 1.15})
	for key, value := range map[string]any{"quota_questions": int64(1 << 62), "cost_usd": 1e308} {
		for _, day := range []string{"01", "02"} {
			seed(t, bench, "users/"+owner+"/llm_usage/2026-01-"+day, map[string]any{"desktop_chat." + key: value})
		}
		if w := serve(t, h, "/v1/payments/overage-info", nil); w.Code != 500 {
			t.Errorf("%s: got %d %s", key, w.Code, w.Body)
		}
	}
}
