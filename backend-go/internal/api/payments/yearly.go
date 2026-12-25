package payments

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	firstYearArm    = "first_year_199"
	firstYearAmount = 19900
	firstYearCoupon = "omi-yearly-switch-first-year-199"
)

type yearlyResponse struct {
	Eligible    bool    `json:"eligible"`
	Reason      string  `json:"reason"`
	Plan        *string `json:"plan_id"`
	Price       *string `json:"price_id"`
	Currency    *string `json:"currency"`
	Monthly     *int64  `json:"monthly_amount"`
	Yearly      *int64  `json:"yearly_amount"`
	Savings     *int64  `json:"savings_amount"`
	FirstPeriod *bool   `json:"first_billing_period"`
	Due         *int64  `json:"amount_due_today"`
	Renews      *int64  `json:"renews_at"`
	Proration   *int64  `json:"proration_date"`
	FirstYear   *int64  `json:"first_year_amount"`
	Arm         *string `json:"experiment_arm"`
}

type yearlyRequest struct {
	headers
	preview, firstYear bool
	issues             []apix.Issue
}

func decodeYearly(in apix.Input) (yearlyRequest, *apix.Error) {
	req := yearlyRequest{headers: requestHeaders(in)}
	req.preview = queryBool(in, "preview", &req.issues)
	req.firstYear = queryBool(in, "first_year_offer", &req.issues)
	return req, nil
}

func queryBool(in apix.Input, field string, issues *[]apix.Issue) bool {
	values := in.Query(field)
	if len(values) == 0 {
		return false
	}
	value := values[len(values)-1]
	switch strings.ToLower(value) {
	case "1", "true", "t", "on", "yes", "y":
		return true
	case "0", "false", "f", "off", "no", "n":
		return false
	default:
		*issues = append(*issues, apix.Issue{Type: "bool_parsing", Loc: []any{"query", field}, Msg: "Input should be a valid boolean, unable to interpret input", Input: value})
		return false
	}
}

func (p Ports) yearlyHandler() apix.HandlerFunc {
	return apix.Typed(decodeYearly, p.yearlySwitch, jsonOutput[yearlyResponse])
}

func (p Ports) yearlySwitch(ctx context.Context, call apix.Call, req yearlyRequest) (yearlyResponse, error) {
	if err := p.checkBYOK(ctx, call, req.headers); err != nil {
		return yearlyResponse{}, err
	}
	if len(req.issues) != 0 {
		return yearlyResponse{}, apix.Invalid(req.issues...)
	}
	if p.clientUsesPlay(ctx, call, req.headers) {
		return yearlyResponse{Reason: "use_google_play"}, nil
	}
	account, err := p.Entitlements.Current(ctx, call)
	if err != nil {
		return yearlyResponse{}, readFailure(err, "")
	}
	if account.StripeSubscription == "" {
		return yearlyResponse{Reason: "no_subscription"}, nil
	}
	arm := p.Access.YearlyArm(ctx, call)
	offer := p.switchOffer(ctx, call, account, req.preview, req.firstYear && arm == firstYearArm)
	if !offer.Eligible {
		return offer, nil
	}
	if arm == "holdout" {
		return yearlyResponse{Reason: arm, Arm: &arm}, nil
	}
	if arm != "" && (arm != firstYearArm || offer.FirstYear != nil) {
		offer.Arm = &arm
	}
	return offer, nil
}

func (p Ports) switchOffer(ctx context.Context, call apix.Call, account Account, preview, firstYear bool) yearlyResponse {
	unavailable := yearlyResponse{Reason: "unavailable"}
	sub, err := p.Stripe.Subscription(ctx, call, account.StripeSubscription, true, "items.data.price")
	if err != nil || !account.matches(sub) {
		return unavailable
	}
	now := p.Clock.Now().Unix()
	target := p.Config.Prices[pro]
	if reason := yearlyRefusal(sub, now, target); reason != "" {
		return yearlyResponse{Reason: reason}
	}
	yearly, err := p.Stripe.Price(ctx, call, target.Annual)
	if err != nil {
		return unavailable
	}
	if yearly.ID != target.Annual || (yearly.Active != nil && !*yearly.Active) ||
		!yearly.recurringAt("year") || yearly.Amount == nil || *yearly.Amount <= 0 {
		return yearlyResponse{Reason: "no_yearly_price"}
	}
	line := sub.Items.Data[0]
	if yearly.Currency != line.Price.Currency {
		return yearlyResponse{Reason: "currency"}
	}
	if *line.Price.Amount > math.MaxInt64/12 || (preview && (line.ID == "" || sub.Customer == "")) {
		return unavailable
	}
	savings := 12*(*line.Price.Amount) - *yearly.Amount
	if savings <= 0 {
		return yearlyResponse{Reason: "no_savings"}
	}
	isFirst := sub.PeriodStart-max(sub.StartDate, sub.TrialEnd) < 7*86400
	planID := pro
	offer := yearlyResponse{Eligible: true, Reason: "eligible", Plan: &planID, Price: &yearly.ID, Currency: &yearly.Currency,
		Monthly: line.Price.Amount, Yearly: yearly.Amount, Savings: &savings, FirstPeriod: &isFirst}
	quote := PreviewRequest{Customer: sub.Customer, Subscription: sub.ID, Item: line.ID, Price: yearly.ID, Proration: now}
	amountOff := *yearly.Amount - firstYearAmount
	if firstYear && amountOff > 0 && p.availableCoupon(ctx, call, amountOff) {
		quote.Coupon = firstYearCoupon
		first := int64(firstYearAmount)
		offer.FirstYear = &first
	}
	if !preview {
		return offer
	}
	return p.previewOffer(ctx, call, offer, quote, amountOff)
}

func (p Ports) availableCoupon(ctx context.Context, call apix.Call, amountOff int64) bool {
	coupon, err := p.YearlyPricing.Coupon(ctx, call, firstYearCoupon)
	return err == nil && coupon.Valid && coupon.Duration == "once" && coupon.PercentOff == 0 &&
		coupon.Currency == "usd" && coupon.AmountOff != nil && *coupon.AmountOff == amountOff
}

func (p Ports) previewOffer(ctx context.Context, call apix.Call, offer yearlyResponse, quote PreviewRequest, amountOff int64) yearlyResponse {
	unavailable := yearlyResponse{Reason: "unavailable"}
	invoice, err := p.YearlyPricing.Preview(ctx, call, quote)
	if err != nil || invoice.AmountDue == nil || *invoice.AmountDue < 0 || invoice.Currency != *offer.Currency {
		return unavailable
	}
	if invalidDiscount(invoice, quote.Coupon != "", amountOff) {
		return yearlyResponse{Reason: "discounted"}
	}
	var end int64
	for _, invoiceLine := range invoice.Lines.Data {
		if !invoiceLine.Proration {
			end = max(end, invoiceLine.Period.End)
		}
	}
	if end <= quote.Proration {
		return unavailable
	}
	offer.Due, offer.Renews, offer.Proration = invoice.AmountDue, &end, &quote.Proration
	return offer
}

func invalidDiscount(invoice Invoice, coupon bool, amount int64) bool {
	if !coupon {
		for _, row := range invoice.DiscountAmounts {
			if row.Amount != 0 {
				return true
			}
		}
		return len(invoice.Discounts) != 0
	}
	var total int64
	for _, row := range invoice.DiscountAmounts {
		if row.Amount < 0 || row.Amount > amount-total {
			return true
		}
		total += row.Amount
	}
	return len(invoice.Discounts) != 1 || total != amount
}

func yearlyRefusal(sub Subscription, now int64, ids PriceIDs) string {
	switch {
	case sub.Status != "active":
		return "status"
	case sub.TrialEnd > now:
		return "trial"
	case sub.CancelAtPeriodEnd || sub.CancelAt != 0:
		return "cancel_scheduled"
	case sub.Schedule != "":
		return "scheduled_change"
	case populated(sub.PendingUpdate):
		return "pending_update"
	case sub.discounted():
		return "discounted"
	case populated(sub.PauseCollection):
		return "paused"
	case sub.CollectionMethod != "" && sub.CollectionMethod != "charge_automatically":
		return "collection_method"
	case len(sub.Items.Data) != 1 || !single(sub.Items.Data[0].Quantity):
		return "items"
	}
	price := sub.Items.Data[0].Price
	currency := sub.Currency
	if currency == "" {
		currency = price.Currency
	}
	switch {
	case !price.recurringAt("month"):
		return "not_monthly"
	case price.Amount == nil || *price.Amount <= 0:
		return "free_price"
	case currency != "usd" || price.Currency != "usd":
		return "currency"
	case price.ID == "" || price.ID != ids.Monthly || ids.Annual == "":
		return "not_offered"
	default:
		return ""
	}
}

func (p Ports) clientUsesPlay(ctx context.Context, call apix.Call, h headers) bool {
	if !p.Config.PlayKeyConfigured || p.Config.PlayMinimum == 0 || !strings.EqualFold(strings.TrimSpace(h.platform), "android") {
		return false
	}
	build := strings.TrimSpace(h.build)
	if len(build) > 9 || !digits(build) {
		return false
	}
	n, err := strconv.Atoi(build)
	if err != nil || n < p.Config.PlayMinimum {
		return false
	}
	if p.Config.PlayAll || playCohort(call.Tenant(), p.Config.PlayCohort) {
		return true
	}
	member, err := p.Access.PlayMember(ctx, call)
	return err == nil && member
}

func digits(s string) bool {
	return s != "" && strings.IndexFunc(s, func(r rune) bool { return r < '0' || r > '9' }) == -1
}

func validCohortUID(uid string) bool {
	return uid != "" && len(uid) <= 256 && strings.TrimSpace(uid) == uid &&
		!strings.Contains(uid, "/") && !strings.HasPrefix(uid, "_ramp")
}

func playCohort(uid, raw string) bool {
	if !validCohortUID(uid) {
		return false
	}
	if strings.EqualFold(strings.TrimSpace(raw), "all") {
		return true
	}
	percent, named := -1, false
	for token := range strings.SplitSeq(raw, ",") {
		name, value, _ := strings.Cut(token, ":")
		value = strings.TrimSpace(value)
		switch strings.ToLower(strings.TrimSpace(name)) {
		case "uid":
			if !validCohortUID(value) {
				return false
			}
			named = named || uid == value
		case "pct":
			parsed, valid := playPercent(value)
			if percent >= 0 || !valid {
				return false
			}
			percent = parsed
		default:
			return false
		}
	}
	hash := sha256.Sum256([]byte("free-tier-cohort:" + uid))
	return named || int(binary.BigEndian.Uint32(hash[:4])%100) < percent
}

func playPercent(value string) (int, bool) {
	if !digits(value) {
		return 0, false
	}
	trimmed := strings.TrimLeft(value, "0")
	if trimmed == "" {
		return 0, true
	}
	n, err := strconv.Atoi(trimmed)
	return n, err == nil && n <= 100
}
