package rules

import (
	"encoding/json"
	"math"
	"os"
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
		{name: "active", row: map[string]any{"plan": "basic"}, want: Basic},
		{name: "inactive", row: map[string]any{"plan": "basic", "status": "inactive"}},
		{name: "legacy free", row: map[string]any{"plan": "free"}, want: Basic},
		{name: "paid at boundary", row: map[string]any{"plan": "plus", "status": "inactive", "current_period_end": at}, want: "plus"},
		{name: "paid missing end", row: map[string]any{"plan": "plus"}, grant: grant, want: Basic},
		{name: "paid null end", row: map[string]any{"plan": "plus", "current_period_end": nil}, grant: grant, want: Basic},
		{name: "paid malformed end", row: map[string]any{"plan": "plus", "current_period_end": "invalid"}, grant: grant, bad: true},
		{name: "paid out of datetime range", row: map[string]any{"plan": "plus", "current_period_end": int64(253402300800)}, bad: true},
		{name: "paid zero end", row: map[string]any{"plan": "plus", "current_period_end": int64(0)}, want: Basic},
		{name: "paid past end", row: map[string]any{"plan": "plus", "current_period_end": at - 1}, want: Basic},
		{name: "paid expired with grant", row: map[string]any{"plan": "plus", "current_period_end": at - 1}, grant: grant, want: "unlimited_v2"},
		{name: "paid before expiry with grant", row: map[string]any{"plan": "plus", "current_period_end": at}, grant: grant, want: "plus"},
		{name: "basic with grant", row: map[string]any{}, grant: grant, want: "unlimited_v2"},
		{name: "bad enum", row: map[string]any{"plan": "unknown"}, bad: true},
		{name: "bad status", row: map[string]any{"status": "unknown"}, bad: true},
		{name: "bad metadata", row: map[string]any{"limits": map[string]any{"transcription_seconds": "invalid"}}, bad: true},
		{name: "valid partial limits", row: map[string]any{"limits": map[string]any{"insights_gained": int64(4)}}, want: Basic},
		{name: "minimum integer limit", row: map[string]any{"limits": map[string]any{"insights_gained": int64(math.MinInt64)}}, want: Basic},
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
		{int64(99), int64(100), nil, Basic},
		{int64(101), int64(102), nil, Basic},
		{float64(99), int64(101), nil, Basic},
		{int64(99), int64(101), []any{map[string]any{"start": int64(100), "end": int64(101)}}, Basic},
		{int64(99), int64(101), []any{map[string]any{"start": int64(99), "end": int64(100)}}, "unlimited_v2"},
	} {
		grant := map[string]any{"campaign_id": "omi_pocket_match_v1", "status": "active", "starts_at": tc.start, "ends_at": tc.end, "paid_coverage": tc.coverage}
		sub := Subscription{Plan: Basic, Active: true}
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

func TestCatalogDrift(t *testing.T) {
	type limit struct {
		Kind  string `json:"kind"`
		Value int    `json:"value"`
	}
	var catalog struct {
		Plans []struct {
			ID          string `json:"id"`
			Display     string `json:"display_name"`
			Phone       string `json:"phone_calls_profile"`
			Allocations map[string]struct {
				Unit  string `json:"unit"`
				Limit limit  `json:"limit"`
			} `json:"allocations"`
		} `json:"plans"`
		Profiles struct {
			Phone map[string]struct {
				Calls    limit `json:"monthly_calls"`
				Duration limit `json:"max_duration_seconds"`
			} `json:"phone_calls"`
		} `json:"allocation_profiles"`
	}
	raw, err := os.ReadFile("../../../../../backend/config/plan_catalog.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &catalog); err != nil {
		t.Fatal(err)
	}
	if len(catalog.Plans) != 6 {
		t.Fatal("plan count changed")
	}
	for _, plan := range catalog.Plans {
		sub, err := ParseSubscription(map[string]any{"subscription": map[string]any{"plan": plan.ID}}, false)
		if err != nil || sub.Plan != plan.ID || PhoneProfile(sub.Plan) != plan.Phone {
			t.Fatalf("catalog identity/profile drift for %s", plan.ID)
		}
		if plan.ID == Basic {
			chat := plan.Allocations["chat"]
			if plan.Display != BasicDisplayName || chat.Unit != "question" || chat.Limit != (limit{"finite", BasicChatQuestions}) {
				t.Fatal("basic trial catalog drift")
			}
		}
	}
	free, paid := catalog.Profiles.Phone["free"], catalog.Profiles.Phone["paid"]
	if len(catalog.Profiles.Phone) != 2 || free.Calls != (limit{"finite", FreeMonthlyCalls}) ||
		free.Duration != (limit{"finite", FreeMaxDurationSeconds}) ||
		paid.Calls.Kind != "unlimited" || paid.Duration.Kind != "unlimited" {
		t.Fatal("phone allocation catalog drift")
	}
}

func TestObserveAccountPlan(t *testing.T) {
	now := time.Unix(1800000000, 0)
	end := now.Unix() + 3600
	promo := func(expires any) map[string]any {
		return map[string]any{"plan": "plus", "status": "active", "granted_at": now.Add(-time.Hour), "expires_at": expires}
	}
	for name, c := range map[string]struct {
		user map[string]any
		want AccountPlan
		err  bool
	}{
		"absent":          {map[string]any{}, AccountPlan{ID: Basic}, false},
		"grant":           {map[string]any{"new_free_transcription_grant": true}, AccountPlan{ID: Basic, NewFree: true}, false},
		"paid":            {map[string]any{"new_free_transcription_grant": true, "subscription": map[string]any{"plan": "unlimited", "status": "active", "current_period_end": end}}, AccountPlan{ID: "unlimited", PaidUntil: end}, false},
		"lapsed":          {map[string]any{"subscription": map[string]any{"plan": "unlimited", "status": "active", "current_period_end": now.Unix() - 1}}, AccountPlan{ID: Basic}, false},
		"malformed":       {map[string]any{"subscription": "x"}, AccountPlan{}, true},
		"prepaid":         {map[string]any{"new_free_transcription_grant": true, "subscription_promo": promo(time.Unix(end, 0))}, AccountPlan{ID: "plus", PaidUntil: end}, false},
		"prepaid ended":   {map[string]any{"subscription_promo": promo(now)}, AccountPlan{ID: Basic}, false},
		"prepaid pending": {map[string]any{"subscription_promo": map[string]any{"plan": "plus", "granted_at": end, "expires_at": end + 1}}, AccountPlan{ID: Basic}, false},
		"prepaid basic":   {map[string]any{"subscription_promo": map[string]any{"plan": "basic", "expires_at": end}}, AccountPlan{ID: Basic}, false},
		"prepaid broken":  {map[string]any{"subscription_promo": promo(math.NaN())}, AccountPlan{}, true},
		"paid first":      {map[string]any{"subscription_promo": promo(end + 9), "subscription": map[string]any{"plan": "unlimited", "status": "active", "current_period_end": end}}, AccountPlan{ID: "unlimited", PaidUntil: end}, false},
	} {
		got, err := ObserveAccountPlan(c.user, now)
		if got != c.want || (err != nil) != c.err {
			t.Errorf("%s: %+v %v, want %+v error %v", name, got, err, c.want, c.err)
		}
	}
}
