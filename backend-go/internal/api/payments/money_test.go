package payments

import (
	"encoding/json"
	"testing"
)

func TestInvoiceDiscountMustMatchExactly(t *testing.T) {
	for _, tc := range []struct {
		amounts string
		invalid bool
	}{
		{`[{"amount":50},{"amount":49}]`, false},
		{`[{"amount":100},{"amount":-1}]`, true},
		{`[{"amount":9223372036854775807},{"amount":9223372036854775807},{"amount":101}]`, true},
	} {
		var invoice Invoice
		if err := json.Unmarshal([]byte(`{"discounts":["di_fixture"],"total_discount_amounts":`+tc.amounts+`}`), &invoice); err != nil {
			t.Fatal(err)
		}
		if invalidDiscount(invoice, true, 99) != tc.invalid {
			t.Errorf("discount amounts %s", tc.amounts)
		}
	}
}

func TestMissingAndNegativeCatalogAmounts(t *testing.T) {
	price := Price{ID: "price_month", Currency: "usd", Recurring: &Recurring{Interval: "month"}}
	if displayablePrice(price) {
		t.Error("missing amount was displayed")
	}
	amount := int64(-1)
	price.Amount = &amount
	if displayablePrice(price) {
		t.Error("negative amount was displayed")
	}
}

func TestYearlyTrialAndCancellationBoundaries(t *testing.T) {
	const now = 1700000000
	ids := PriceIDs{Monthly: "monthly", Annual: "yearly"}
	amount := int64(2999)
	line := Item{Price: Price{ID: ids.Monthly, Currency: "usd", Amount: &amount, Recurring: &Recurring{Interval: "month"}}}
	for _, tc := range []struct {
		sub  Subscription
		want string
	}{
		{Subscription{Status: "trialing", TrialEnd: now + 1}, "status"},
		{Subscription{Status: "active", TrialEnd: now + 1, CancelAtPeriodEnd: true}, "trial"},
		{Subscription{Status: "active", TrialEnd: now, CancelAtPeriodEnd: true}, "cancel_scheduled"},
		{Subscription{Status: "active", CancelAt: now + 1}, "cancel_scheduled"},
		{Subscription{Status: "active", TrialEnd: now}, ""},
	} {
		tc.sub.Items.Data = []Item{line}
		if got := yearlyRefusal(tc.sub, now, ids); got != tc.want {
			t.Errorf("subscription %+v: got %q, want %q", tc.sub, got, tc.want)
		}
	}
}
