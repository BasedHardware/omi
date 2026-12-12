package payments

import (
	"context"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type priceResponse struct {
	ID          string `json:"id"`
	Plan        string `json:"plan_id"`
	Title       string `json:"title"`
	Price       string `json:"price_string"`
	Description string `json:"description"`
	Subtitle    string `json:"subtitle"`
	Eyebrow     string `json:"eyebrow"`
	Interval    string `json:"interval"`
	Amount      int64  `json:"unit_amount"`
	Currency    string `json:"currency"`
	Total       string `json:"billing_total"`
	Active      bool   `json:"is_active"`
}

type plansResponse struct {
	Plans []priceResponse `json:"plans"`
}

func (p Ports) availablePlans(ctx context.Context, call apix.Call, h headers) (plansResponse, error) {
	budget := 24 * time.Second
	if p.Config.CatalogBudget != nil {
		budget = *p.Config.CatalogBudget
	}
	ctx, cancel := context.WithTimeout(ctx, budget)
	defer cancel()
	account, err := p.Entitlements.Catalog(ctx, call)
	if err != nil {
		if ctx.Err() != nil && call.Err() == nil {
			return plansResponse{}, exhausted()
		}
		return plansResponse{}, readFailure(err, "Failed to fetch available plans")
	}
	billing, err := p.billingPlan(ctx, call, account)
	if ctx.Err() != nil && call.Err() == nil {
		return plansResponse{}, exhausted()
	}
	if err != nil {
		return plansResponse{}, err
	}
	if billing.currency != "" && billing.currency != "usd" && h.currency != "1" {
		return plansResponse{}, refusal(409, reasonCurrency, "Please update Omi to change plans in your billing currency.")
	}
	currentPlan, legacy := p.displayPlan(account, h, &billing)
	offers := p.catalogOffers(ctx, call, currentPlan, h.platform, legacy, billing)
	if ctx.Err() != nil && call.Err() == nil {
		return plansResponse{}, exhausted()
	}
	if len(offers) == 0 {
		status := 500
		if billing.currency != "" {
			status = 409
		}
		return plansResponse{}, refusal(status, reasonCurrency, "No plans are available in your billing currency. Please contact support.")
	}
	if billing.currency == "" && currentPlan == basic {
		offers = p.localizePlans(ctx, call, h, account.StripeCustomer, offers)
	}
	return plansResponse{offers}, nil
}

func (p Ports) displayPlan(account Account, h headers, billing *billingPlan) (string, bool) {
	currentPlan := account.ValidPlan
	if currentPlan == "" {
		currentPlan = basic
	}
	legacy := !p.Config.showNewPlans(h)
	if legacy {
		if account.Plan == operator {
			billing.current = p.legacyPrice(billing.current)
			billing.scheduled = p.legacyPrice(billing.scheduled)
		}
		if currentPlan == operator {
			currentPlan = neo
		}
	}
	if account.CancelAtPeriodEnd {
		billing.current, billing.scheduled = "", ""
	}
	return currentPlan, legacy
}

func (p Ports) catalogOffers(ctx context.Context, call apix.Call, currentPlan, platform string, legacy bool, billing billingPlan) []priceResponse {
	var offers []priceResponse
	for _, definition := range p.Config.visiblePlans(currentPlan, platform, legacy) {
		ids := p.Config.Prices[definition.id]
		for _, interval := range []struct {
			id     string
			annual bool
		}{{ids.Monthly, false}, {ids.Annual, true}} {
			if interval.id == "" {
				continue
			}
			price, err := p.Stripe.Price(ctx, call, interval.id)
			if err != nil || price.ID != interval.id {
				continue
			}
			price, ok := p.catalogPrice(ctx, call, price, billing.currency, billing.withOption)
			if !ok || !displayablePrice(price) {
				continue
			}
			offers = append(offers, catalogOffer(definition, price, interval.annual, price.ID == billing.current || price.ID == billing.scheduled))
		}
	}
	return offers
}

func displayablePrice(price Price) bool {
	return price.ID != "" && price.Amount != nil && *price.Amount >= 0 && price.Currency != "" && price.Recurring != nil && price.Recurring.Interval != ""
}

func exhausted() error {
	return &apix.Error{Status: 503, Reason: reasonUnavailable, Header: map[string]string{"Retry-After": "1"},
		Detail: map[string]any{"error": "billing_read_budget_exhausted", "retryable": true}}
}

type billingPlan struct {
	currency, current, scheduled string
	withOption                   bool
}

func (p Ports) billingPlan(ctx context.Context, call apix.Call, account Account) (billingPlan, error) {
	if account.Plan == basic || !account.Active || !strings.HasPrefix(account.StripeSubscription, "sub_") ||
		(account.PeriodEnd != nil && *account.PeriodEnd != 0 && *account.PeriodEnd <= p.Clock.Now().Unix()) {
		return billingPlan{}, nil
	}
	badCurrency := refusal(503, reasonCurrency, "Could not verify your billing currency. Please try again.")
	sub, err := p.Stripe.Subscription(ctx, call, account.StripeSubscription, false)
	if err != nil || !account.matches(sub) || len(sub.Items.Data) == 0 || sub.Items.Data[0].Price.ID == "" {
		return billingPlan{}, badCurrency
	}
	bill := billingPlan{currency: sub.Currency}
	price := sub.Items.Data[0].Price
	bill.current = price.ID
	if bill.currency == "" {
		bill.currency = price.Currency
	}
	amount, err := p.billedOption(ctx, call, price, strings.ToLower(bill.currency))
	if err != nil {
		return billingPlan{}, badCurrency
	}
	bill.withOption = amount != 0
	if len(bill.currency) != 3 {
		return billingPlan{}, badCurrency
	}
	bill.currency = strings.ToLower(bill.currency)
	if sub.Customer != "" {
		if scheduled, scheduleErr := p.Stripe.ScheduledPrice(ctx, call, sub.Customer); scheduleErr == nil {
			bill.scheduled = scheduled
		}
	}
	return bill, nil
}

func (p Ports) legacyPrice(id string) string {
	if id != "" {
		old, target := p.Config.Prices[operator], p.Config.Prices[neo]
		switch {
		case id == old.Monthly && target.Monthly != "":
			return target.Monthly
		case id == old.Annual && target.Annual != "":
			return target.Annual
		}
	}
	return id
}

func catalogOffer(plan plan, price Price, annual, active bool) priceResponse {
	title, description, monthly := plan.title+" Monthly", plan.description, *price.Amount
	if annual {
		title = plan.title + " Annual"
		description = strings.TrimSpace(description + " " + plan.annual)
		monthly = floorDiv(monthly, 12)
	}
	return priceResponse{price.ID, plan.id, title, catalogMoney(monthly, price.Currency) + "/mo",
		description, plan.subtitle, plan.eyebrow, price.Recurring.Interval, *price.Amount, price.Currency,
		catalogMoney(*price.Amount, price.Currency), active}
}

func floorDiv(n, d int64) int64 {
	if n < 0 && n%d != 0 {
		return n/d - 1
	}
	return n / d
}

func (p Ports) localizePlans(ctx context.Context, call apix.Call, h headers, customer string, offers []priceResponse) []priceResponse {
	ids := make([]string, 0, len(offers))
	for _, entry := range offers {
		ids = append(ids, entry.ID)
	}
	currency, amounts, err := p.buyerPrices(ctx, call, h, customer, ids, true)
	if err != nil || len(amounts) == 0 || ctx.Err() != nil {
		return offers
	}
	localized := slices.Clone(offers)
	for i, entry := range localized {
		entry.Amount, entry.Currency = amounts[entry.ID], currency
		monthly := entry.Amount
		if entry.Interval != "month" {
			monthly = floorDiv(monthly, 12)
		}
		text, ok := p.checkoutMoney(monthly, currency)
		if !ok {
			return offers
		}
		entry.Price = text + "/mo"
		entry.Total, _ = p.checkoutMoney(entry.Amount, currency)
		localized[i] = entry
	}
	return localized
}

func (c Config) visiblePlans(current, platform string, legacy bool) []plan {
	platform = strings.ToLower(platform)
	mobile := platform == "ios" || platform == "android"
	desktop := platform == "macos" || platform == "windows"
	var result []plan
	for _, id := range []string{neo, operator, architect, plus, pro} {
		switch {
		case legacy && id == operator:
			continue
		case id == current:
		case !c.MultiPlan && id != pro:
			continue
		case c.MultiPlan && mobile && (current == operator || current == architect):
			continue
		case c.MultiPlan && mobile && (id == neo || id == operator || id == architect):
			continue
		case c.MultiPlan && desktop && (id == neo || id == plus || id == pro):
			continue
		case c.MultiPlan && platform == "web" && id == neo:
			continue
		}
		details := planDetails(id, c)
		if legacy {
			switch id {
			case architect:
				details.title = "Omi Pro"
			case neo:
				details.title = "Unlimited Plan"
			}
		}
		result = append(result, details)
	}
	return result
}

func (c Config) showNewPlans(h headers) bool {
	switch strings.ToLower(h.platform) {
	case "web":
		return true
	case "macos":
		return h.version == "" || versionAtLeast(h.version, c.DesktopVersion)
	case "windows":
		return h.version == "" || versionAtLeast(h.version, c.WindowsVersion)
	case "ios", "android":
		return h.version != "" && versionAtLeast(h.version, c.MobileVersion)
	default:
		return false
	}
}

func versionAtLeast(version, floor string) bool {
	v, vBuild, vHas := versionParts(version)
	f, fBuild, fHas := versionParts(floor)
	switch slices.Compare(v[:], f[:]) {
	case 1:
		return true
	case -1:
		return false
	default:
		return !vHas || !fHas || vBuild >= fBuild
	}
}

func versionParts(raw string) (parts [3]int64, build int64, hasBuild bool) {
	base, suffix, hasBuild := strings.Cut(strings.TrimLeft(raw, "v"), "+")
	build, err := strconv.ParseInt(strings.TrimSpace(suffix), 10, 64)
	if err != nil {
		build = 0
	}
	for i, part := range strings.Split(base, ".") {
		n, err := strconv.ParseInt(strings.TrimSpace(part), 10, 64)
		if err != nil {
			return [3]int64{}, 0, false
		}
		if i < len(parts) {
			parts[i] = n
		}
	}
	return parts, build, hasBuild
}
