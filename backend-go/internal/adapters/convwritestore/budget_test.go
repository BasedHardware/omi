package convwritestore

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestChoiceAuthority(t *testing.T) {
	db := docstoretest.Open(t)
	c := apitest.CallForTest(t, "owner")
	now := time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	b := Budget{Polls: &Polls{Docs: db.Store, Clock: clock.Fixed{T: now}, SubscriptionLaunch: now.AddDate(0, -1, 0)}, Stage: "local"}
	if ok, err := b.Admitted(t.Context(), c); err != nil || ok {
		t.Fatal("missing cohort admitted", err)
	}
	b.Fallback = "all"
	if ok, err := b.Admitted(t.Context(), c); ok || err != nil {
		t.Fatal("disabled gate admitted", err)
	}
	b.Enabled = true
	for raw, want := range map[string]bool{"": false, "uid:owner,bad": false, "uid:owner": true, "pct:100": true, "all": true} {
		b.Fallback = raw
		if ok, err := b.Admitted(t.Context(), c); ok != want || err != nil {
			t.Fatal(raw, ok, err)
		}
	}
	b.Fallback = "all"
	if ok, reason, err := b.Allowance(t.Context(), c, ""); !ok || reason != "" || err != nil {
		t.Fatal("missing user", ok, reason, err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if ok, reason, err := b.Allowance(ctx, c, ""); ok || reason != "allowance_unavailable" || err != nil {
		t.Fatal("unavailable", ok, reason, err)
	}
	for path, data := range map[string]row{
		"rollout_cohorts/held-content": {"environment": "prod", "tokens": "all"},
		"users/owner":                  {"subscription": row{"plan": "basic", "status": "active"}},
		"users/owner/hourly_usage/one": {"year": 2026, "month": 12, "id": "2026-12-01-00", "transcription_seconds": 18000},
	} {
		if _, err := db.Raw.Doc(path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	if ok, err := b.Admitted(t.Context(), c); err != nil || ok {
		t.Fatal("wrong stage", err)
	}
	if managed, reason, err := b.Allowance(t.Context(), c, ""); err != nil || managed || reason != "plan_allowance_exhausted" {
		t.Fatal(managed, reason, err)
	}
}

func TestBudgetFunding(t *testing.T) {
	db := docstoretest.Open(t)
	now := time.Date(2026, 12, 12, 0, 0, 0, 0, time.UTC)
	b := Budget{Polls: &Polls{Docs: db.Store, Clock: clock.Fixed{T: now}, SubscriptionLaunch: now.AddDate(0, -3, 0), SupportCredit: true}}
	put := func(path string, data row) {
		t.Helper()
		if _, err := db.Raw.Doc("users/owner"+path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	check := func(user row, want bool, reason string, keys ...string) {
		t.Helper()
		put("", user)
		got, why, err := b.Allowance(t.Context(), apitest.CallForTest(t, "owner", keys...), "")
		if err != nil || got != want || why != reason {
			t.Fatalf("got %v %q %v, want %v %q", got, why, err, want, reason)
		}
	}
	const spent = "plan_allowance_exhausted"
	put("/hourly_usage/current", row{"year": 2026, "month": 12, "id": "2026-12-01-00", "transcription_seconds": 18100})
	grant := row{"seconds": 100, "granted_at": now.AddDate(0, 0, -2).Unix(), "expires_at": now.AddDate(0, 0, 3).Unix()}
	u := row{"support_transcription_credit": row{"a": grant}}
	check(u, false, spent)
	grant["baseline_seconds"] = 18001
	check(u, true, "support_credit")
	grant["granted_at"] = now.AddDate(0, -1, 0).Unix()
	grant["baseline_seconds"] = 0
	grant["seconds"] = 150
	grant["allowance_seconds"] = 18000
	put("/hourly_usage/past", row{"year": 2026, "month": 11, "id": "2026-11-15-00", "transcription_seconds": 18050})
	check(u, false, spent)
	grant["seconds"] = 151
	check(u, true, "support_credit")
	check(row{"subscription": row{"plan": "unlimited_v2", "status": "inactive", "current_period_end": now.Unix() + 60}}, true, "")
	check(row{"subscription": row{"plan": "basic", "status": "inactive"}}, false, "subscription_inactive")
	state := row{"active": true, "last_seen_at": now}
	u = row{"byok": state}
	check(u, false, spent, "deepgram")
	b.DeepgramStreaming = true
	check(u, false, spent, "openai")
	check(u, true, "byok", "deepgram")
	state["last_seen_at"] = now.AddDate(0, 0, -8)
	check(u, false, spent, "deepgram")
	b.Admission = func(context.Context, apix.Call) (bool, bool) { return true, false }
	check(row{"first_device_paired_at": now.AddDate(0, 0, -6)}, true, "first_pairing_window")
	check(row{"first_device_paired_at": now.AddDate(0, 0, -7)}, false, spent)
	grace := row{"invoice_id": "invoice", "started_at": now.Unix() - 1, "expires_at": now.Unix() + 172799, "consumed_at": nil}
	check(row{"cloud_admission_grace": grace}, true, "declined_trial_grace")
	grace["consumed_at"] = now.Unix()
	check(row{"cloud_admission_grace": grace}, false, spent)
	put("/hourly_usage/current", row{"year": 2026, "month": 12, "id": "2026-12-01-00", "transcription_seconds": 10})
	check(row{"subscription": row{"plan": "basic"}}, false, spent)
	put("/conversations/recent", row{"source": "omi", "created_at": now.AddDate(0, 0, -1)})
	check(row{"keep": true}, true, "first_pairing_window")
	put("/conversations/old", row{"source": "friend", "created_at": now.AddDate(0, 0, -9)})
	check(row{"first_device_paired_at": now}, false, spent)
}
