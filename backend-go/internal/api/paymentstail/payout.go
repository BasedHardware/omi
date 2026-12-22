package paymentstail

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) connect(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	country := query(in, "country")
	if a.Connect == "" {
		if !a.Exists {
			return output{}, fail(404, "User not found")
		}
		if strings.TrimSpace(country) == "" {
			return output{}, fail(400, "Country is required")
		}
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	key := c.Operation("link")
	if a.Connect == "" {
		key = digest(c.Tenant(), "connect")
	}
	link, err := p.Stripe.Link(ctx, c, key, a.Connect, country)
	if err != nil {
		return result(nil, err)
	}
	if link.Account == "" || a.Connect != "" && link.Account != a.Connect {
		return output{}, unavailable()
	}
	if a.Connect == "" {
		err = p.Store.Save(ctx, c, Change{Connect: link.Account})
	}
	return result(link, err)
}

func (p Ports) refresh(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Connect == "" || a.Connect != in.Path("account_id") {
		return output{}, fail(403, "Forbidden")
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	return result(p.Stripe.Link(ctx, c, c.Operation("refresh"), a.Connect, ""))
}

func (p Ports) countries(ctx context.Context, c apix.Call, _ apix.Input) (output, error) {
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	return result(p.Stripe.Countries(ctx, c))
}

func (p Ports) connected(ctx context.Context, c apix.Call, a Account) (bool, error) {
	if a.Connect == "" {
		return false, nil
	}
	if p.Stripe == nil {
		return false, unavailable()
	}
	return p.Stripe.Onboarded(ctx, c, a.Connect)
}

func (p Ports) onboarded(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	complete, err := p.connected(ctx, c, a)
	return result(object{"onboarding_complete": complete}, err)
}

func (p Ports) methods(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	complete, err := p.connected(ctx, c, a)
	status := object{"stripe": "not_connected", "paypal": "not_connected", "default": nil}
	if a.Default != "" {
		status["default"] = a.Default
	}
	if a.PayPal != nil {
		status["paypal"] = "connected"
	}
	if complete {
		status["stripe"] = "connected"
	} else if a.Connect != "" {
		status["stripe"] = "incomplete"
	}
	return result(status, err)
}

func (p Ports) save(ctx context.Context, c apix.Call, ch Change) (output, error) {
	if p.Store == nil {
		return output{}, unavailable()
	}
	return result(object{"status": "success"}, p.Store.Save(ctx, c, ch))
}

func (p Ports) setMethod(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	fields, err := body(in, false)
	if err != nil {
		return output{}, err
	}
	method, err := text(fields, "method", 0, 0)
	if err != nil {
		return output{}, err
	}
	if method != "stripe" && method != "paypal" {
		return output{}, fail(400, "Invalid method")
	}
	return p.save(ctx, c, Change{Default: method})
}

func (p Ports) paypalSave(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	fields, err := body(in, false)
	if err != nil {
		return output{}, err
	}
	email, err := text(fields, "email", 0, 0)
	if err != nil {
		return output{}, err
	}
	url, err := text(fields, "paypalme_url", 0, 0)
	if err != nil {
		return output{}, err
	}
	url = strings.ToLower(url)
	if url != "" && !strings.HasPrefix(url, "http") {
		url = "https://" + url
	}
	return p.save(ctx, c, Change{PayPal: &PayPal{Email: strings.ToLower(email), URL: url}, Default: "paypal", Auto: true})
}

func (p Ports) paypalGet(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if a.PayPal == nil {
		return result((*PayPal)(nil), err)
	}
	details := *a.PayPal
	details.URL = strings.ReplaceAll(details.URL, "https://", "")
	return result(details, err)
}

func (s AppSubscription) owned(uid, app string) bool {
	return s.ID != "" && (s.Owner == uid && s.App == app || s.Recorded && (s.Owner == "" || s.Owner == uid) && (s.App == "" || s.App == app))
}

func (s AppSubscription) cancellable() bool {
	return !s.Scheduled && (s.Status == "active" || s.Status == "trialing" || s.Status == "past_due" || s.Status == "unpaid")
}

func (s AppSubscription) ended() bool {
	return s.Status == "canceled" || s.Status == "incomplete_expired"
}

func (p Ports) appRead(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	app := in.Path("app_id")
	subs, err := p.Stripe.Purchases(ctx, c, app)
	if err != nil {
		return output{}, fail(500, "Could not retrieve subscription information")
	}
	var latest *AppSubscription
	var can bool
	for _, sub := range subs {
		if !sub.owned(c.Tenant(), app) {
			continue
		}
		if latest == nil {
			latest = &sub
		}
		can = can || sub.cancellable()
	}
	return ok(object{"subscription": latest, "has_cancellable_subscription": can})
}

func (p Ports) appCancel(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	app := in.Path("app_id")
	subs, err := p.Stripe.Purchases(ctx, c, app)
	incomplete := err != nil
	seen := map[string]bool{}
	var end *int64
	var scheduled, confirmed bool
	for _, s := range subs {
		if !s.owned(c.Tenant(), app) {
			incomplete = true
			continue
		}
		if seen[s.ID] || s.Status == "incomplete" || s.Status == "paused" {
			continue
		}
		seen[s.ID] = true
		s = p.cancelCandidate(ctx, c, app, s)
		if !s.Scheduled && !s.ended() {
			incomplete = true
			continue
		}
		confirmed = true
		if !s.ended() {
			scheduled = true
			if s.End != nil && (end == nil || *s.End > *end) {
				end = s.End
			}
		}
	}
	if incomplete {
		return output{}, fail(503, "Could not confirm cancellation for all purchases. Please try again.")
	}
	if !confirmed {
		return output{}, fail(404, "Active subscription not found for this app")
	}
	message := "Subscription already ended."
	if scheduled {
		message = "Subscription scheduled for cancellation at the end of the current billing period"
	}
	return ok(object{"status": "success", "message": message, "cancel_at_period_end": scheduled, "current_period_end": end})
}

func (p Ports) cancelCandidate(ctx context.Context, c apix.Call, app string, s AppSubscription) AppSubscription {
	if !s.cancellable() {
		return s
	}
	updated, err := p.Stripe.CancelApp(ctx, c, digest(c.Tenant(), app, s.ID), s.ID)
	if err != nil || updated.ID != s.ID {
		return s
	}
	return updated
}
