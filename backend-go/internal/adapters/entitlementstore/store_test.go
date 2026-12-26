package entitlementstore_test

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	phone "github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-entitlements"

func seed(t *testing.T, bench docstoretest.Bench, path string, fields map[string]any) {
	t.Helper()
	if _, err := bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func TestStoredPlanAndNoWrites(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)
	at := now.Unix()
	plans := entitlementstore.NewPlans(bench.Store, clock.Fixed{T: now}, entitlementstore.PlanConfig{ReferralCampaign: true})
	noCampaign := entitlementstore.NewPlans(bench.Store, clock.Fixed{T: now}, entitlementstore.PlanConfig{})
	grant := map[string]any{"campaign_id": "omi_pocket_match_v1", "status": "active", "starts_at": at, "ends_at": at + 1}
	coveredGrant := map[string]any{
		"campaign_id": "omi_pocket_match_v1", "status": "active", "starts_at": at, "ends_at": at + 1,
		"paid_coverage": []any{map[string]any{"start": at, "end": at + 1}},
	}
	for _, tc := range []struct {
		id          string
		user        map[string]any
		want        phone.Profile
		bad         bool
		campaignOff bool
	}{
		{id: "absent", want: phone.ProfileFree},
		{id: "missing", user: map[string]any{"time_zone": "UTC"}, want: phone.ProfileFree},
		{id: "legacy", user: map[string]any{"subscription": map[string]any{"plan": "free"}}, want: phone.ProfileFree},
		{id: "inactive", user: map[string]any{"subscription": map[string]any{"plan": "basic", "status": "inactive"}}, want: phone.ProfileFree},
		{id: "28056-projected", user: map[string]any{"subscription": map[string]any{"plan": "architect", "status": "inactive", "current_period_end": at}}, want: phone.ProfilePaid},
		{id: "28056-stale-fail-open", user: map[string]any{"subscription": map[string]any{"plan": "plus", "status": "active", "current_period_end": at - 1}}, want: phone.ProfileFree},
		{id: "paid-future", user: map[string]any{"subscription": map[string]any{"plan": "plus", "current_period_end": at + 1}}, want: phone.ProfilePaid},
		{id: "pending-cancel", user: map[string]any{"subscription": map[string]any{"plan": "unlimited", "cancel_at_period_end": true, "current_period_end": float64(at + 1)}}, want: phone.ProfilePaid},
		{id: "legacy-wire-types", user: map[string]any{"subscription": map[string]any{
			"plan": "plus", "cancel_at_period_end": "no", "current_period_end": strconv.FormatInt(at, 10) + ".0",
		}}, want: phone.ProfilePaid},
		{id: "canceled-expired", user: map[string]any{"subscription": map[string]any{"plan": "plus", "status": "inactive", "current_period_end": at - 1}}, want: phone.ProfileFree},
		{id: "unmapped-canceled-status", user: map[string]any{"subscription": map[string]any{"plan": "plus", "status": "canceled", "current_period_end": at + 1}}, bad: true},
		{id: "zero", user: map[string]any{"subscription": map[string]any{"plan": "plus", "current_period_end": int64(0)}}, want: phone.ProfileFree},
		{id: "grant-guard", user: map[string]any{"subscription": map[string]any{"plan": "plus"}, "referral_campaign_grant": grant}, want: phone.ProfileFree},
		{id: "grant", user: map[string]any{"subscription": map[string]any{"plan": "basic"}, "referral_campaign_grant": grant}, want: phone.ProfilePaid},
		{id: "grant-after-expiry", user: map[string]any{"subscription": map[string]any{"plan": "plus", "current_period_end": at - 1}, "referral_campaign_grant": grant}, want: phone.ProfilePaid},
		{id: "grant-covered", user: map[string]any{"subscription": map[string]any{"plan": "basic"}, "referral_campaign_grant": coveredGrant}, want: phone.ProfileFree},
		{id: "grant-disabled", user: map[string]any{"subscription": map[string]any{"plan": "basic"}, "referral_campaign_grant": grant}, want: phone.ProfileFree, campaignOff: true},
		{id: "bad-end", user: map[string]any{"subscription": map[string]any{"plan": "plus", "current_period_end": "invalid"}, "referral_campaign_grant": grant}, bad: true},
		{id: "bad-row", user: map[string]any{"subscription": "old"}, bad: true},
		{id: "bad-enum", user: map[string]any{"subscription": map[string]any{"plan": "made-up"}}, bad: true},
		{id: "bad-limit", user: map[string]any{"subscription": map[string]any{"limits": map[string]any{"insights_gained": "invalid"}}}, bad: true},
		{id: "bad-metadata", user: map[string]any{"subscription": map[string]any{"deprecation_message": true}}, bad: true},
	} {
		t.Run(tc.id, func(t *testing.T) {
			path := "users/" + tc.id
			if tc.user != nil {
				seed(t, bench, path, tc.user)
			}
			var before time.Time
			if tc.user != nil {
				row, err := bench.Raw.Doc(path).Get(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				before = row.UpdateTime
			}
			resolver := plans
			if tc.campaignOff {
				resolver = noCampaign
			}
			got, err := resolver.Plan(t.Context(), apitest.CallForTest(t, tc.id))
			if tc.bad {
				if !errors.Is(err, rules.ErrSubscription) || got.Profile != "" {
					t.Fatalf("malformed returned %+v, %v", got, err)
				}
			} else if err != nil || got.Profile != tc.want {
				t.Fatalf("plan = %+v, %v; want %s", got, err, tc.want)
			}
			if tc.user == nil {
				if bench.Exists(t, path) {
					t.Fatal("Plan provisioned a missing user")
				}
				return
			}
			after, err := bench.Raw.Doc(path).Get(t.Context())
			if err != nil || !after.UpdateTime.Equal(before) {
				t.Fatalf("Plan changed stored row: err=%v", err)
			}
		})
	}
}

func TestFencedAndFailedPlan(t *testing.T) {
	bench := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(bench.Raw.Doc("users/"+owner).Path, "/")[1]
	var reads atomic.Int64
	store, openErr := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads.Add(int64(count)) },
		Write:   func(_, _, _ string) { t.Error("Plan wrote to Firestore") },
	})
	if openErr != nil {
		t.Fatal(openErr)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	plans := entitlementstore.NewPlans(store, clock.Fixed{}, entitlementstore.PlanConfig{})
	call := apitest.CallForTest(t, owner)
	if got, err := plans.Plan(t.Context(), call); err != nil || got.Profile != phone.ProfileFree || reads.Load() != 2 {
		t.Fatalf("missing subscription returned %+v, %v after %d reads; want Free after two reads", got, err, reads.Load())
	}
	bench.Mark(t, owner, map[string]any{"wipe_status": "deleting"})
	reads.Store(0)
	got, err := plans.Plan(t.Context(), call)
	if !errors.Is(err, docstore.ErrOwnerDeleting) || got.Profile != "" || reads.Load() != 1 {
		t.Fatalf("deletion returned %+v, %v after %d reads; want refusal after one read", got, err, reads.Load())
	}
	if bench.Exists(t, "users/"+owner) {
		t.Fatal("Plan wrote a user behind the deletion fence")
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	got, err = plans.Plan(ctx, call)
	if err == nil || got.Profile != "" {
		t.Fatalf("cancelled read returned %+v, %v", got, err)
	}
}

func TestSliceOneRoutesOnFirestore(t *testing.T) {
	bench := docstoretest.Open(t)
	now := clock.Fixed{T: time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)}
	unit := entitlements.Unit(entitlements.Ports{Store: entitlementstore.NewUsage(bench.Store), Clock: now})
	kit, err := apitest.Mount(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Clock: now})
	if err != nil {
		t.Fatal(err)
	}
	base := "users/" + owner
	seed(t, bench, base, map[string]any{"time_zone": "America/New_York"})
	cutoff := map[string]any{}
	for _, feature := range []string{"a", "b", "c", "d", "e", "f"} {
		cutoff[feature] = map[string]any{"m": map[string]any{"input_tokens": 1}}
	}
	seed(t, bench, base+"/llm_usage/2026-01-14", cutoff)
	seed(t, bench, base+"/llm_usage/z-extra", map[string]any{"desktop_chat": map[string]any{"cost_usd": 0.1234567}})
	seed(t, bench, base+"/llm_usage/2026-01-13", map[string]any{"desktop_chat": map[string]any{"cost_usd": 1}})
	seed(t, bench, base+"/hourly_usage/2026-01-15-02", map[string]any{"year": 2026, "month": 1, "day": 15, "hour": 2, "speech_seconds": 7})
	serve := func(path string, status int) string {
		t.Helper()
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/users/me/"+path, nil)
		req.Header.Set("Authorization", apitest.Bearer(owner))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != status {
			t.Fatalf("%s: status=%d body=%s", path, w.Code, w.Body)
		}
		return w.Body.String()
	}
	if got := serve("paywall", 200); got != `{"paywalled":false}` {
		t.Fatal(got)
	}
	if got := serve("trial", 200); !strings.Contains(got, `"trial_remaining_seconds":0`) || !strings.Contains(got, `"30_chat_questions_per_month"`) {
		t.Fatal(got)
	}
	if got := serve("llm-usage?days=1", 200); strings.Count(got, `"feature":`) != 5 || !strings.Contains(got, `"desktop_chat"`) || strings.Contains(got, `"feature":"f"`) {
		t.Fatal(got)
	}
	if got := serve("llm-usage/top-features?days=1", 200); strings.Count(got, `"feature":`) != 3 {
		t.Fatal(got)
	}
	if got := serve("llm-usage/total", 200); got != `{"total_cost_usd":1.123457}` {
		t.Fatal(got)
	}
	for _, period := range []string{"today", "monthly", "yearly", "all_time"} {
		got := serve("usage?period="+period+"&time_zone=invalid", 200)
		if !strings.Contains(got, `"`+period+`":{`) || !strings.Contains(got, `"speech_seconds":7`) {
			t.Fatal(got)
		}
	}
	if got := serve("llm-usage/top-features?days=366&limit=0", 422); !strings.Contains(got, `"ctx":{"le":365}`) ||
		!strings.Contains(got, `"ctx":{"ge":1}`) {
		t.Fatal(got)
	}

	if got := serve("llm-usage/top-features?days=9999999999999999999999&limit=1__0", 422); !strings.Contains(got, `"ctx":{"le":365}`) || !strings.Contains(got, `"type":"int_parsing"`) {
		t.Error(got)
	}
	if got := serve("llm-usage?days=1_0.0", 200); !strings.Contains(got, `"period_days":10`) {
		t.Error(got)
	}
	serve("llm-usage?days=-_1", 422)
	if got := serve("llm-usage?days="+strings.Repeat("9", 4301), 422); !strings.Contains(got, `"type":"int_parsing_size"`) {
		t.Error(got)
	}
	serve("usage?period=week", 422)
	serve("usage-quota", 404)
	serve("subscription", 404)
}

func TestSummaryScansPastFirstPage(t *testing.T) {
	bench := docstoretest.Open(t)
	const collection = "users/" + owner + "/llm_usage/"
	const cutoff = "2026-01-14"
	fields := map[string]any{"chat": map[string]any{"model": map[string]any{"input_tokens": 1}}}
	seed(t, bench, collection+"2026-01-13", fields)
	writer := bench.Raw.BulkWriter(t.Context())
	for i := range 501 {
		path := fmt.Sprintf("%s%s-%03d", collection, cutoff, i)
		if _, err := writer.Set(bench.Raw.Doc(path), fields); err != nil {
			t.Fatal(err)
		}
	}
	writer.End()

	store := entitlementstore.NewUsage(bench.Store)
	summary, err := store.Summary(t.Context(), apitest.CallForTest(t, owner), cutoff)
	if err != nil || summary.Tokens["chat"] != (entitlements.Tokens{Input: 501}) {
		t.Fatalf("summary = %+v, %v, want 501 in-range input tokens across both pages", summary, err)
	}
}
