package paymentstailstore_test

import (
	"testing"
)

// TestUpgradeReceiptBindsTerms pins F1 on PR #28235: an identical upgrade retry replays
// its receipt, while any change to the confirmed commercial terms reaches the provider
// under a new key instead of replaying the earlier success.
func TestUpgradeReceiptBindsTerms(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	const base = `{"price_id":"price_2","switch_now":true,"first_year_offer":false,"proration_date":1800000000,"expected_amount_due":1000}`
	upgrade := func(body string) {
		t.Helper()
		s.check(t, example{"POST", "/v1/payments/upgrade-subscription", body, "upgraded"}, 200)
	}
	upgrade(base)
	upgrade(base)
	if n := s.f.upgrade.Load(); n != 1 {
		t.Fatalf("identical retry called Upgrade %d times, want 1", n)
	}
	changed := []string{
		`{"price_id":"price_2","switch_now":true,"first_year_offer":true,"proration_date":1800000000,"expected_amount_due":1000}`,
		`{"price_id":"price_2","switch_now":true,"first_year_offer":false,"proration_date":1800000060,"expected_amount_due":1000}`,
		`{"price_id":"price_2","switch_now":true,"first_year_offer":false,"proration_date":1800000000,"expected_amount_due":2000}`,
		`{"price_id":"price_2","switch_now":true,"first_year_offer":false,"proration_date":1800000000,"expected_amount_due":1000,"promotion_code":"SAVE"}`,
	}
	for i, body := range changed {
		upgrade(body)
		if n := s.f.upgrade.Load(); n != int32(i+2) {
			t.Fatalf("changed terms %s replayed the cached receipt: Upgrade calls %d, want %d", body, n, i+2)
		}
	}
	keys := 0
	s.f.upgradeKeys.Range(func(any, any) bool { keys++; return true })
	if keys != len(changed)+1 {
		t.Fatalf("distinct provider keys %d, want %d", keys, len(changed)+1)
	}
	// Changed terms still pass validation before any provider call.
	s.check(t, example{"POST", "/v1/payments/upgrade-subscription", `{"price_id":"price_2","switch_now":false,"first_year_offer":true}`, "refresh"}, 409)
	if n := s.f.upgrade.Load(); n != int32(len(changed)+1) {
		t.Fatal("refused terms reached the provider")
	}
}
