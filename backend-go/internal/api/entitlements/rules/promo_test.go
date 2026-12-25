package rules

import (
	"math"
	"testing"
	"time"
)

// The rows match PAIRS in backend/tests/unit/test_plan_authority_seam.py: both languages use one rule.
func TestPromoFloorCountsAGrantOnlyWhileNothingPaidIsRunning(t *testing.T) {
	now := time.Unix(1800000000, 0)
	later, past := now.Unix()+3600, now.Unix()-1
	paid := func(end any) map[string]any {
		return map[string]any{"plan": "plus", "status": "active", "current_period_end": end}
	}
	with := func(row map[string]any, key string, value any) map[string]any {
		row[key] = value
		return row
	}
	for name, c := range map[string]struct {
		row            map[string]any
		alone, prepaid string
	}{
		"free":                  {map[string]any{"plan": "basic", "status": "active"}, Basic, "unlimited_v2"},
		"paid":                  {paid(later), "plus", "plus"},
		"cancelled but running": {with(paid(later), "cancel_at_period_end", true), "plus", "plus"},
		"lapsed":                {paid(past), Basic, "unlimited_v2"},
		"missing end":           {paid(nil), Basic, "unlimited_v2"},
		"zero end":              {paid(int64(0)), Basic, "unlimited_v2"},
	} {
		grant := func(status string, ends int64) map[string]any {
			return map[string]any{"plan": "unlimited_v2", "status": status, "granted_at": past, "expires_at": ends}
		}
		planIs(t, name+", prepaid", c.row, grant("active", later), now, c.prepaid)
		planIs(t, name+", refunded grant", c.row, grant("revoked", later), now, c.alone)
		planIs(t, name+", ended grant", c.row, grant("active", past), now, c.alone)
		planIs(t, name+", no grant", c.row, nil, now, c.alone)
	}
	if _, err := PromoFloor(Subscription{Plan: Basic}, map[string]any{"plan": "plus", "expires_at": math.NaN()}, now); err == nil {
		t.Error("a grant with no readable clock was accepted")
	}
}

func planIs(t *testing.T, name string, row, promo map[string]any, now time.Time, want string) {
	t.Helper()
	sub, err := ParseSubscription(map[string]any{"subscription": row}, false)
	if err != nil {
		t.Fatal(name, err)
	}
	floor, err := PromoFloor(sub, promo, now)
	if err != nil {
		t.Fatal(name, err)
	}
	if got, err := floor.ValidPlan(now, nil); err != nil || got != want {
		t.Errorf("%s: %q %v, want %q", name, got, err, want)
	}
}
