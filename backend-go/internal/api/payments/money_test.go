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
