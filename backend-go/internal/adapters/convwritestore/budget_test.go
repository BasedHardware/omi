package convwritestore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestChoiceAuthority(t *testing.T) {
	db := docstoretest.Open(t)
	c := apitest.CallForTest(t, "owner")
	now := time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	b := Budget{Polls: &Polls{Docs: db.Store, Clock: clock.Fixed{T: now}, SubscriptionLaunch: now.AddDate(0, -1, 0)}, Enabled: true, Stage: "local", Fallback: "all"}
	if ok, err := b.Admitted(t.Context(), c); err != nil || !ok {
		t.Fatal("confirmed miss", err)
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
