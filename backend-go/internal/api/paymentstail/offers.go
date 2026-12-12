package paymentstail

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) retention(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Subscription == "" {
		return output{}, fail(400, noSub)
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	return p.once(ctx, c, "retention", scope(a), func(c apix.Call, key string) (any, error) {
		return p.Stripe.Retain(ctx, c, BillingCommand{Key: key, Account: a})
	})
}

func (p Ports) preview(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Subscription == "" {
		return ok(Terms{Experiment: "cancel-flow-offer"})
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	terms, err := p.Stripe.CancelFlow(ctx, c, BillingCommand{Account: a, Order: Order{Reason: query(in, "reason")}}, false)
	terms.Experiment = "cancel-flow-offer"
	return result(terms, err)
}

func (p Ports) accept(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	o, err := readOrder(in, "flow")
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Subscription == "" {
		return output{}, fail(400, noSub)
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	return p.once(ctx, c, "cancel-flow", scope(a), func(c apix.Call, key string) (any, error) {
		terms, e := p.Stripe.CancelFlow(ctx, c, BillingCommand{Key: key, Account: a, Order: o}, true)
		terms.Experiment = "cancel-flow-offer"
		terms.Arm = "offer"
		return terms, e
	})
}

func (p Ports) ownerState(a Account) object {
	w := a.Window
	if w.Present && !w.Start.IsZero() && !w.End.IsZero() {
		if w.Redeemed || !a.Free() || !p.Clock.Now().Before(w.End) {
			return object{"state": "expired", "expires_at": w.End.Unix()}
		}
		if p.OwnerPrice != "" {
			return object{"state": "open", "expires_at": w.End.Unix(), "regular_amount": 26991, "offer_amount": 19900, "currency": "usd", "promotion_code": "new_owner_offer", "price_id": p.OwnerPrice}
		}
	}
	return object{"state": "unavailable"}
}

func (p Ports) openWindow(ctx context.Context, c apix.Call, a Account, source string) (object, error) {
	if !a.Window.Present && a.Fresh() && a.Flags.TrialEligible && a.Flags.Currency == "usd" && p.OwnerPrice != "" && (a.Flags.Owner || source != "") {
		w, err := p.Store.Open(ctx, c, p.Clock.Now(), source)
		if err != nil {
			return nil, err
		}
		a.Window = w
	}
	return p.ownerState(a), nil
}

func (p Ports) start(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	return result(p.openWindow(ctx, c, a, ""))
}

func (p Ports) decline(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	response := object{"experiment": "paywall-decline-offer"}
	const source = "paywall_decline_offer"
	f := a.Flags
	if f.PlayClient || !a.Fresh() || !f.TrialEligible || f.Currency != "usd" || p.OwnerPrice == "" || a.Window.Present && a.Window.Source != source {
		return ok(response)
	}
	switch f.Decline {
	case "control":
	case "long_trial":
		response["trial_days"] = 30
	case "first_year_199":
		offer, e := p.openWindow(ctx, c, a, source)
		if e != nil {
			return result(nil, e)
		}
		response["new_owner_offer"] = offer
	default:
		return ok(response)
	}
	response["arm"] = f.Decline
	return ok(response)
}

func (p Ports) onboarding(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	assign := true
	if len(in.Query("assign")) > 0 {
		value, issues := apix.QueryBool(in, "assign")
		if issues != nil {
			return output{}, apix.Invalid(issues...)
		}
		assign = value
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Flags.PlayClient {
		return ok(object{})
	}
	return result(p.Store.Assign(ctx, c, p.Clock.Now(), a.Flags, assign))
}

func (p Ports) sweep(ctx context.Context, c apix.Call, _ apix.Input) (output, error) {
	if p.Notify == nil || p.Reminders == nil {
		return output{}, unavailable()
	}
	owners, err := p.Reminders.Due(ctx, c, p.Clock.Now())
	if err != nil {
		return result(nil, err)
	}
	var sent, failed int
	for _, uid := range owners {
		send, e := p.Reminders.Reserve(ctx, c, uid, p.Clock.Now())
		if e != nil {
			failed++
			continue
		}
		if !send {
			continue
		}
		push := Reminder{
			Owner: uid,
			Key:   digest("new_owner_offer", uid),
			Title: "Last day for your new-owner price",
			Body:  "Your first year of Omi Pro is $199 instead of $269.91 until tomorrow. After that, Pro is full price.",
		}
		if e = p.Notify.Send(ctx, c, push); e != nil {
			failed++
		} else {
			sent++
		}
	}
	return ok(object{"sent": sent, "failed": failed})
}

func (p Ports) plans(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	trigger := query(in, "trigger")
	switch trigger {
	case "proactive_agent", "screen_context", "usage_budget", "mcp_daily_cap":
	default:
		if len(in.Query("trigger")) > 0 {
			return output{}, apix.Invalid(apix.Issue{Type: "literal_error", Loc: []any{"query", "trigger"}, Input: trigger, Msg: "Invalid storefront trigger"})
		}
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if !a.Flags.Storefront {
		return output{}, fail(404, "Storefront is not enabled")
	}
	if p.Catalog == nil {
		return output{}, unavailable()
	}
	if a.Flags.HideUI {
		return ok(object{
			"schema_version": 2, "catalog_revision": p.Catalog.Revision(), "show_subscription_ui": false, "tiers": []string{},
			"header": nil, "current": nil, "yearly_toggle_label": nil,
			"usage": object{"kind": "unavailable", "percent": nil, "period_id": nil, "reset_label": nil, "meter_line": nil, "nudge_line": nil, "pro_gates": []string{}},
		})
	}
	return result(p.Catalog.Plans(ctx, c, Storefront{Account: a, Source: query(in, "source"), Trigger: trigger, Locale: query(in, "locale"), Region: in.Header("X-Omi-Storefront-Region")}))
}
