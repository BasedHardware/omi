package rules

import (
	"math"
	"testing"
	"time"
)

func TestValidPlan(t *testing.T) {
	now := time.Unix(1768000000, 0)
	at := now.Unix()
	grant := map[string]any{"campaign_id": "omi_pocket_match_v1", "status": "active", "starts_at": at, "ends_at": at + 1}
	for _, tc := range []struct {
		name  string
		row   map[string]any
		grant any
		want  string
		bad   bool
	}{
		{name: "active", row: map[string]any{"plan": "basic"}, want: basic},
		{name: "inactive", row: map[string]any{"plan": "basic", "status": "inactive"}},
		{name: "legacy free", row: map[string]any{"plan": "free"}, want: basic},
		{name: "paid at boundary", row: map[string]any{"plan": "plus", "status": "inactive", "current_period_end": at}, want: "plus"},
		{name: "paid missing end", row: map[string]any{"plan": "plus"}, grant: grant, want: basic},
		{name: "paid null end", row: map[string]any{"plan": "plus", "current_period_end": nil}, grant: grant, want: basic},
		{name: "paid malformed end", row: map[string]any{"plan": "plus", "current_period_end": "invalid"}, grant: grant, bad: true},
		{name: "paid out of datetime range", row: map[string]any{"plan": "plus", "current_period_end": int64(253402300800)}, bad: true},
		{name: "paid zero end", row: map[string]any{"plan": "plus", "current_period_end": int64(0)}, want: basic},
		{name: "paid past end", row: map[string]any{"plan": "plus", "current_period_end": at - 1}, want: basic},
		{name: "paid expired with grant", row: map[string]any{"plan": "plus", "current_period_end": at - 1}, grant: grant, want: "unlimited_v2"},
		{name: "paid before expiry with grant", row: map[string]any{"plan": "plus", "current_period_end": at}, grant: grant, want: "plus"},
		{name: "basic with grant", row: map[string]any{}, grant: grant, want: "unlimited_v2"},
		{name: "bad enum", row: map[string]any{"plan": "unknown"}, bad: true},
		{name: "bad status", row: map[string]any{"status": "unknown"}, bad: true},
		{name: "bad metadata", row: map[string]any{"limits": map[string]any{"transcription_seconds": "invalid"}}, bad: true},
		{name: "valid partial limits", row: map[string]any{"limits": map[string]any{"insights_gained": int64(4)}}, want: basic},
		{name: "minimum integer limit", row: map[string]any{"limits": map[string]any{"insights_gained": int64(math.MinInt64)}}, want: basic},
		{name: "minimum float limit is out of range", row: map[string]any{"limits": map[string]any{"insights_gained": float64(math.MinInt64)}}, bad: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			sub, err := ParseSubscription(map[string]any{"subscription": tc.row}, false)
			var got string
			if err == nil {
				got, err = sub.ValidPlan(now, tc.grant)
			}
			if (err != nil) != tc.bad || got != tc.want {
				t.Fatalf("plan=%q err=%v, want %q (bad=%t)", got, err, tc.want, tc.bad)
			}
		})
	}
}

func TestReferralWindowAndCoverage(t *testing.T) {
	now := time.Unix(100, 0)
	for _, tc := range []struct {
		start, end any
		coverage   []any
		want       string
	}{
		{int64(100), int64(101), nil, "unlimited_v2"},
		{int64(99), int64(100), nil, basic},
		{int64(101), int64(102), nil, basic},
		{float64(99), int64(101), nil, basic},
		{int64(99), int64(101), []any{map[string]any{"start": int64(100), "end": int64(101)}}, basic},
		{int64(99), int64(101), []any{map[string]any{"start": int64(99), "end": int64(100)}}, "unlimited_v2"},
	} {
		grant := map[string]any{"campaign_id": "omi_pocket_match_v1", "status": "active", "starts_at": tc.start, "ends_at": tc.end, "paid_coverage": tc.coverage}
		sub := Subscription{Plan: basic, Active: true}
		got, err := sub.ValidPlan(now, grant)
		if err != nil || got != tc.want {
			t.Errorf("grant %v: got %q, %v; want %q", grant, got, err, tc.want)
		}
	}
}

func TestRenewalProjectionAndProAlias(t *testing.T) {
	for _, tc := range []struct {
		id       string
		provider any
		want     bool
	}{
		{"s1", nil, true},
		{"different", nil, false},
		{"s1", "play", false},
	} {
		row := map[string]any{"plan": "pro", "stripe_subscription_id": "s1", "provider": tc.provider}
		user := map[string]any{"subscription": row, "stripe_renewal_state": map[string]any{"subscription_id": tc.id, "cancel_at_period_end": true}}
		s, err := ParseSubscription(user, false)
		if err != nil || s.Plan != "architect" || s.CancelAtPeriodEnd != tc.want {
			t.Fatalf("parse %v: %+v, %v", tc, s, err)
		}
		if _, err := ParseSubscription(user, true); err == nil {
			t.Fatal("retired pro alias was accepted")
		}
	}
}
