package paymentstore_test

import (
	"encoding/json"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Python oracle: backend/database/play_subscriptions.py has_play_history,
// backend/utils/new_owner_offer.py reader_for and evaluate, and
// backend/routers/new_owner_offer.py _response (USD, exclude_none=True).
// Even a purchase bound without a grant blocks a fresh offer, but an
// already promised window survives that history until the exact deadline.
func TestNewOwnerOfferPlayHistoryParity(t *testing.T) {
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	config := payments.Config{
		Markup: 1.15, NewOwnerEnabled: true, NewOwnerCoupon: "coupon_fixture",
		Prices: map[string]payments.PriceIDs{"unlimited_v2": {Annual: "price_fixture"}},
	}
	available := map[string]any{
		"state": "available", "regular_amount": float64(26991), "offer_amount": float64(19900),
		"currency": "usd", "promotion_code": "new_owner_offer", "price_id": "price_fixture",
	}
	unavailable := map[string]any{"state": "unavailable"}
	bound := map[string]any{"play_purchase_bound": true}
	for _, tc := range []struct {
		name    string
		fields  map[string]any
		history bool
		window  map[string]any
		want    map[string]any
	}{
		{"absent", map[string]any{}, false, nil, available},
		{"cleared", map[string]any{
			"play_current_purchase": nil, "play_pending_purchase": "",
			"play_billing_customer": false, "play_purchase_bound": false,
		}, false, nil, available},
		{"current", map[string]any{"play_current_purchase": "current"}, true, nil, unavailable},
		{"pending", map[string]any{"play_pending_purchase": "pending"}, true, nil, unavailable},
		{"past customer", map[string]any{"play_billing_customer": true}, true, nil, unavailable},
		{"bound only", bound, true, nil, unavailable},
		{"bound during window", bound, true, map[string]any{
			"started_at": now.Add(-time.Hour), "expires_at": now.Add(time.Hour), "redeemed_at": nil,
		}, map[string]any{
			"state": "open", "expires_at": float64(now.Add(time.Hour).Unix()),
			"regular_amount": float64(26991), "offer_amount": float64(19900),
			"currency": "usd", "promotion_code": "new_owner_offer", "price_id": "price_fixture",
		}},
		{"bound at deadline", bound, true, map[string]any{
			"started_at": now.Add(-time.Hour), "expires_at": now,
		}, map[string]any{"state": "expired", "expires_at": float64(now.Unix())}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			bench := docstoretest.Open(t)
			const user, offer = "users/" + owner, "new_owner_offers/" + owner
			seed(t, bench, user, tc.fields)
			before := updateTime(t, bench, user)
			var windowTime time.Time
			if tc.window != nil {
				seed(t, bench, offer, tc.window)
				windowTime = updateTime(t, bench, offer)
			}

			store := paymentstore.New(bench.Store, clock.Fixed{T: now}, paymentstore.Config{RolloutStage: "local"})
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
			account, _, err := store.NewOwner(t.Context(), call)
			if err != nil || account.PlayHistory != tc.history {
				t.Fatalf("PlayHistory = %v, want %v, err = %v", account.PlayHistory, tc.history, err)
			}

			h := handler(t, bench, now, nil, config)
			w := serve(t, h, "/v1/payments/new-owner-offer", nil)
			var got map[string]any
			if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil || w.Code != 200 || !maps.Equal(got, tc.want) {
				t.Fatalf("GET = %d %s, want 200 %v", w.Code, w.Body, tc.want)
			}
			if !updateTime(t, bench, user).Equal(before) || bench.Exists(t, offer) != (tc.window != nil) ||
				(tc.window != nil && !updateTime(t, bench, offer).Equal(windowTime)) {
				t.Fatal("read changed the user or offer window")
			}
		})
	}
}
