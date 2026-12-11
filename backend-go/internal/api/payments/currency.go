package payments

import (
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

//go:embed checkout_formats.json
var checkoutFormatsJSON []byte

//go:embed management_prices.json
var managementPricesJSON []byte

type moneyFormat struct {
	Prefix   string `json:"prefix"`
	Digits   int    `json:"digits"`
	Exponent int    `json:"stripe_exponent"`
}

type managementPrice struct {
	ID       string `json:"id"`
	Plan     string `json:"plan"`
	Interval string `json:"interval"`
	Currency string `json:"currency"`
}

type managementCatalog struct {
	Recognized []managementPrice `json:"recognized"`
	Management []managementPrice `json:"management"`
}

type billingCatalog struct {
	formats map[string]moneyFormat
	prices  managementCatalog
}

func loadBillingCatalog() billingCatalog {
	var catalog billingCatalog
	if json.Unmarshal(checkoutFormatsJSON, &catalog.formats) != nil {
		catalog.formats = nil
	}
	if json.Unmarshal(managementPricesJSON, &catalog.prices) != nil {
		catalog.prices = managementCatalog{}
	}
	return catalog
}

func (p Ports) localCurrency(h headers) string {
	switch p.Config.CurrencyMode {
	case "android":
		if !strings.EqualFold(strings.TrimSpace(h.platform), "android") {
			return ""
		}
	case "all":
	default:
		return ""
	}
	country := strings.ToUpper(strings.TrimSpace(h.region))
	if len(country) != 2 || country[0] < 'A' || country[0] > 'Z' || country[1] < 'A' || country[1] > 'Z' || country == "US" {
		return ""
	}
	currency := p.Config.LocalAmounts.Countries[country]
	amounts := p.Config.LocalAmounts.Currencies[currency]
	format, ok := p.catalog.formats[currency]
	if !ok || currency == "usd" || !validLocalAmount(currency, amounts.Monthly, format) || !validLocalAmount(currency, amounts.Annual, format) {
		return ""
	}
	return currency
}

func validLocalAmount(currency string, amount int64, format moneyFormat) bool {
	if currency == "huf" || currency == "twd" || currency == "isk" || currency == "ugx" {
		if amount%100 != 0 {
			return false
		}
	}
	return amount > 0 && amount%power10(max(0, format.Exponent-format.Digits)) == 0
}

func (p Ports) buyerPrices(ctx context.Context, call apix.Call, h headers, customer string, ids []string, cached bool) (string, map[string]int64, error) {
	local := p.localCurrency(h)
	if len(ids) == 0 || (local == "" && customer == "") {
		return "", nil, nil
	}
	rows, fixed, err := p.buyerPriceRows(ctx, call, customer, ids, cached)
	if err != nil || fixed == "usd" {
		if local == "" {
			err = nil
		}
		return "", nil, err
	}
	currency := local
	if fixed != "" {
		currency = fixed
	}
	amounts := buyerAmounts(currency, fixed != "", p.Config.LocalAmounts.Currencies[currency], rows)
	return currency, amounts, nil
}

func (p Ports) buyerPriceRows(ctx context.Context, call apix.Call, customer string, ids []string, cached bool) (map[string]Price, string, error) {
	rows := make(map[string]Price, len(ids))
	foreign := false
	for _, id := range ids {
		price, err := p.Stripe.PriceOptions(ctx, call, id, cached)
		if err != nil {
			return nil, "", err
		}
		rows[id] = price
		for option := range price.Options {
			foreign = foreign || option != price.Currency
		}
	}
	if !foreign || customer == "" {
		return rows, "", nil
	}
	row, err := p.Stripe.Customer(ctx, call, customer)
	return rows, strings.ToLower(row.Currency), err
}

func buyerAmounts(currency string, fixed bool, approved intervalAmounts, rows map[string]Price) map[string]int64 {
	if currency == "" {
		return nil
	}
	amounts := make(map[string]int64, len(rows))
	for id, price := range rows {
		amount := price.option(currency)
		if amount == 0 || (!fixed && !approvedPrice(price, currency, amount, approved.Monthly, approved.Annual)) {
			return nil
		}
		amounts[id] = amount
	}
	return amounts
}

func approvedPrice(price Price, currency string, amount, monthly, annual int64) bool {
	if price.Currency == currency || price.Recurring == nil {
		return false
	}
	switch price.Recurring.Interval {
	case "month":
		return amount == monthly
	case "year":
		return amount == annual
	default:
		return false
	}
}

func (p Price) option(currency string) int64 {
	amount := p.Options[currency].Amount
	if p.Currency == currency {
		amount = p.Amount
	}
	if amount == nil || *amount <= 0 {
		return 0
	}
	return *amount
}

func (p Ports) billedOption(ctx context.Context, call apix.Call, price Price, currency string) (int64, error) {
	if price.Currency == "" || currency == "" || price.Currency == currency {
		return 0, nil
	}
	if price.Options == nil && price.ID != "" {
		expanded, err := p.Stripe.PriceOptions(ctx, call, price.ID, false)
		if err != nil {
			return 0, err
		}
		return expanded.option(currency), nil
	}
	return price.option(currency), nil
}

func (p Ports) catalogPrice(ctx context.Context, call apix.Call, price Price, currency string, billedInOption bool) (Price, bool) {
	if currency == "" || price.Currency == currency {
		return price, true
	}
	if price.Recurring == nil {
		return Price{}, false
	}
	if billedInOption {
		amount, err := p.billedOption(ctx, call, price, currency)
		if err != nil || amount == 0 || price.Active == nil || !*price.Active {
			return Price{}, false
		}
		price.Currency, price.Amount = currency, &amount
		return price, true
	}
	planID := p.Config.RecognizedPrices[price.ID]
	for _, binding := range p.catalog.prices.Recognized {
		if binding.ID == price.ID {
			planID = binding.Plan
			break
		}
	}
	for _, binding := range p.catalog.prices.Management {
		if binding.Plan != planID || binding.Currency != currency || binding.Interval != price.Recurring.Interval {
			continue
		}
		target, err := p.Stripe.Price(ctx, call, binding.ID)
		valid := err == nil && target.ID == binding.ID && target.Currency == currency && target.Live == price.Live &&
			target.Active != nil && *target.Active && target.recurringAt(binding.Interval) && target.Recurring.Count == 1 &&
			target.Amount != nil && *target.Amount > 0
		return target, valid
	}
	return Price{}, false
}

func power10(n int) int64 {
	result := int64(1)
	for range n {
		result *= 10
	}
	return result
}

func grouped(n int64) string {
	raw := strconv.FormatInt(n, 10)
	start := 0
	if n < 0 {
		start = 1
	}
	for i := len(raw) - 3; i > start; i -= 3 {
		raw = raw[:i] + "," + raw[i:]
	}
	return raw
}

func decimalMoney(amount int64, exponent, digits int) string {
	if exponent == 0 && digits == 0 {
		return grouped(amount)
	}
	divisor := power10(exponent)
	sign := ""
	if amount < 0 {
		sign = "-"
	}
	whole, fraction := amount/divisor, amount%divisor
	if whole < 0 {
		whole = -whole
	}
	if fraction < 0 {
		fraction = -fraction
	}
	if digits > exponent {
		fraction *= power10(digits - exponent)
	}
	if digits < exponent {
		factor := power10(exponent - digits)
		fraction = (fraction + factor/2) / factor
		if fraction == power10(digits) {
			whole++
			fraction = 0
		}
	}
	amountText := sign + grouped(whole)
	if digits != 0 {
		amountText += fmt.Sprintf(".%0*d", digits, fraction)
	}
	return amountText
}

func catalogMoney(amount int64, currency string) string {
	code := strings.ToLower(strings.TrimSpace(currency))
	exponent := 2
	switch code {
	case "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "vnd", "vuv", "xaf", "xof", "xpf":
		exponent = 0
	case "bhd", "jod", "kwd", "omr", "tnd":
		exponent = 3
	}
	digits := exponent
	if amount%power10(exponent) == 0 {
		digits = 0
	}
	rendered := decimalMoney(amount, exponent, digits)
	if code == "usd" {
		return "US$" + rendered
	}
	return rendered + " " + strings.ToUpper(code)
}

func (p Ports) checkoutMoney(amount int64, currency string) (string, bool) {
	format, ok := p.catalog.formats[currency]
	if !ok {
		return "", false
	}
	return format.Prefix + decimalMoney(amount, format.Exponent, format.Digits), true
}
