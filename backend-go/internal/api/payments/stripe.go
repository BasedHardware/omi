package payments

import (
	"encoding/json"
)

// Price is the subset of Stripe's Price object used by the read routes.
type Price struct {
	ID        string     `json:"id"`
	Currency  string     `json:"currency"`
	Amount    *int64     `json:"unit_amount"`
	Active    *bool      `json:"active"`
	Live      bool       `json:"livemode"`
	Recurring *Recurring `json:"recurring"`
	Options   map[string]struct {
		Amount *int64 `json:"unit_amount"`
	} `json:"currency_options"`
}

// Recurring is Stripe's price interval.
type Recurring struct {
	Interval string `json:"interval"`
	Count    int64  `json:"interval_count"`
}

// Subscription is the billing state read from Stripe. Expandable references in
// these requests are IDs except for the prices and discounts explicitly expanded.
type Subscription struct {
	ID                string            `json:"id"`
	Customer          string            `json:"customer"`
	Status            string            `json:"status"`
	Currency          string            `json:"currency"`
	TrialEnd          int64             `json:"trial_end"`
	StartDate         int64             `json:"start_date"`
	PeriodStart       int64             `json:"current_period_start"`
	CancelAt          int64             `json:"cancel_at"`
	CancelAtPeriodEnd bool              `json:"cancel_at_period_end"`
	Schedule          string            `json:"schedule"`
	PendingUpdate     json.RawMessage   `json:"pending_update"`
	PauseCollection   json.RawMessage   `json:"pause_collection"`
	CollectionMethod  string            `json:"collection_method"`
	Discount          json.RawMessage   `json:"discount"`
	Discounts         []json.RawMessage `json:"discounts"`
	Metadata          map[string]string `json:"metadata"`
	Items             struct {
		Data []Item `json:"data"`
	} `json:"items"`
}

// Item is a subscription line with its price.
type Item struct {
	ID       string `json:"id"`
	Quantity int64  `json:"quantity"`
	Price    Price  `json:"price"`
}

// Customer supplies the fixed billing currency and retention metadata.
type Customer struct {
	ID       string            `json:"id"`
	Object   string            `json:"object"`
	Deleted  json.RawMessage   `json:"deleted"`
	Currency string            `json:"currency"`
	Metadata map[string]string `json:"metadata"`
}

// Coupon supplies the terms of the yearly price experiment.
type Coupon struct {
	Valid      bool    `json:"valid"`
	Duration   string  `json:"duration"`
	PercentOff float64 `json:"percent_off"`
	Currency   string  `json:"currency"`
	AmountOff  *int64  `json:"amount_off"`
}

// PreviewRequest contains only fields used by Stripe's read-only invoice preview.
type PreviewRequest struct {
	Customer, Subscription, Item, Price, Coupon string
	Proration                                   int64
}

// Invoice is the read-only preview returned by Stripe.
type Invoice struct {
	Currency        string            `json:"currency"`
	AmountDue       *int64            `json:"amount_due"`
	Discounts       []json.RawMessage `json:"discounts"`
	DiscountAmounts []struct {
		Amount int64 `json:"amount"`
	} `json:"total_discount_amounts"`
	Lines struct {
		Data []struct {
			Proration bool `json:"proration"`
			Period    struct {
				End int64 `json:"end"`
			} `json:"period"`
		} `json:"data"`
	} `json:"lines"`
}

func (a Account) matches(sub Subscription) bool {
	return sub.ID == a.StripeSubscription && (a.StripeCustomer == "" || sub.Customer == a.StripeCustomer)
}

func populated(raw json.RawMessage) bool {
	switch string(raw) {
	case "", "null", "{}", "[]", "false":
		return false
	default:
		return true
	}
}

func (s Subscription) discounted() bool { return populated(s.Discount) || len(s.Discounts) != 0 }

func single(n int64) bool { return n == 0 || n == 1 }

func (p Price) recurringAt(interval string) bool {
	return p.Recurring != nil && p.Recurring.Interval == interval && single(p.Recurring.Count)
}
