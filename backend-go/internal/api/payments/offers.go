package payments

import (
	"context"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type newOwnerResponse struct {
	State    string `json:"state"`
	Expires  *int64 `json:"expires_at,omitempty"`
	Regular  int64  `json:"regular_amount,omitempty"`
	Offer    int64  `json:"offer_amount,omitempty"`
	Currency string `json:"currency,omitempty"`
	Code     string `json:"promotion_code,omitempty"`
	Price    string `json:"price_id,omitempty"`
}

func (p Ports) newOwnerOffer(ctx context.Context, call apix.Call, h headers) (newOwnerResponse, error) {
	if err := p.checkBYOK(ctx, call, h); err != nil {
		return newOwnerResponse{}, err
	}
	account, window, err := p.Entitlements.NewOwner(ctx, call)
	if err != nil {
		return newOwnerResponse{}, readFailure(err, "")
	}
	price := p.Config.newOwnerPrice()
	configured := strings.TrimSpace(p.Config.NewOwnerCoupon) != "" && price != ""
	offer := ownerOffer(account, window, p.Clock.Now(), configured, p.Config.NewOwnerEnabled)
	usdBuyer := price == "" || p.ownerUSDBuyer(ctx, call, h, account.StripeCustomer, price)
	switch offer.State {
	case "available":
		if !usdBuyer {
			return newOwnerResponse{State: "unavailable"}, nil
		}
	case "open":
	default:
		return offer, nil
	}
	offer.Regular, offer.Offer, offer.Currency = 26991, 19900, "usd"
	offer.Code, offer.Price = "new_owner_offer", price
	return offer, nil
}

func (p Ports) ownerUSDBuyer(ctx context.Context, call apix.Call, h headers, customer, price string) bool {
	currency, amounts, err := p.buyerPrices(ctx, call, h, customer, []string{price}, false)
	return err == nil && (len(amounts) == 0 || currency == "usd")
}

func ownerOffer(a Account, window Window, now time.Time, configured, enabled bool) newOwnerResponse {
	free := a.ValidPlan == basic || a.ValidPlan == ""
	unavailable := newOwnerResponse{State: "unavailable"}
	if window.Present {
		if window.Started.IsZero() || window.Expires.IsZero() {
			return unavailable
		}
		expires := window.Expires.Unix()
		if window.Redeemed || !free || !now.Before(window.Expires) {
			return newOwnerResponse{State: "expired", Expires: &expires}
		}
		if !configured {
			return unavailable
		}
		return newOwnerResponse{State: "open", Expires: &expires}
	}
	if !enabled || !configured || !free || a.StripeCustomer != "" || a.PlayHistory {
		return unavailable
	}
	return newOwnerResponse{State: "available"}
}

type retentionResponse struct {
	Eligible   bool    `json:"eligible"`
	Percent    int     `json:"percent_off"`
	Months     int     `json:"duration_months"`
	Regular    *int64  `json:"regular_amount"`
	Discounted *int64  `json:"discounted_amount"`
	Currency   *string `json:"currency"`
}

func (p Ports) retentionOffer(ctx context.Context, call apix.Call, h headers) (retentionResponse, error) {
	if err := p.checkBYOK(ctx, call, h); err != nil {
		return retentionResponse{}, err
	}
	account, err := p.Entitlements.Current(ctx, call)
	if err != nil {
		return retentionResponse{}, readFailure(err, "")
	}
	return p.retentionQuote(ctx, call, account), nil
}

func (p Ports) retentionQuote(ctx context.Context, call apix.Call, account Account) retentionResponse {
	offer := retentionResponse{Percent: 50, Months: 3}
	if account.StripeSubscription == "" {
		return offer
	}
	sub, err := p.Stripe.Subscription(ctx, call, account.StripeSubscription, true, "items.data.price", "discounts")
	if err != nil || !account.matches(sub) || sub.Customer == "" || strings.TrimSpace(sub.Customer) != sub.Customer {
		return offer
	}
	customer, err := p.Stripe.Customer(ctx, call, sub.Customer)
	if err != nil || customer.Object != "customer" || customer.ID != sub.Customer || customer.Metadata == nil ||
		(len(customer.Deleted) != 0 && string(customer.Deleted) != "false") {
		return offer
	}
	return p.retentionTerms(ctx, call, sub, customer)
}

func (p Ports) retentionTerms(ctx context.Context, call apix.Call, sub Subscription, customer Customer) retentionResponse {
	offer := retentionResponse{Percent: 50, Months: 3}
	claimed := customer.Metadata["omi_retention_offer_subscription"]
	if customer.Metadata["omi_cancel_offer_subscription"] != "" || sub.Metadata["omi_cancel_offer_applied"] != "" ||
		sub.Metadata["prepaid_code_redemption"] == "1" || (sub.Status != "active" && sub.Status != "past_due") ||
		sub.Metadata["omi_retention_offer_applied"] != "" || sub.Schedule != "" || sub.discounted() ||
		(claimed != "" && claimed != sub.ID) || len(sub.Items.Data) != 1 {
		return offer
	}
	line := sub.Items.Data[0]
	if !line.Price.recurringAt("month") {
		return offer
	}
	amount, currency := line.Price.Amount, line.Price.Currency
	alternative, err := p.billedOption(ctx, call, line.Price, sub.Currency)
	if err != nil {
		return offer
	}
	if alternative != 0 {
		amount, currency = &alternative, sub.Currency
	}
	if amount == nil || *amount <= 0 || currency == "" {
		return offer
	}
	quantity := line.Quantity
	if quantity == 0 {
		quantity = 1
	}
	if quantity < 0 || *amount > math.MaxInt64/quantity {
		return offer
	}
	regular := *amount * quantity
	discounted := floorDiv(regular, 2)
	offer.Eligible, offer.Regular, offer.Discounted = true, &regular, &discounted
	offer.Currency = &currency
	return offer
}
