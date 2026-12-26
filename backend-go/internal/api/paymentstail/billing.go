package paymentstail

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func digest(parts ...string) string {
	h := sha256.New()
	for _, part := range parts {
		h.Write([]byte(strconv.Itoa(len(part)) + ":" + part))
	}
	return hex.EncodeToString(h.Sum(nil))
}

// once keeps remote effects outside retriable Firestore callbacks. Ambiguous outcomes
// must be recovered by the provider under the same key, including after lease expiry.
func (p Ports) once(ctx context.Context, c apix.Call, kind, identity string, run func(apix.Call, string) (any, error)) (output, error) {
	if p.Ledger == nil {
		return output{}, unavailable()
	}
	key := digest(c.Tenant(), kind, identity)
	r, err := p.Ledger.Begin(ctx, c, key, kind == "monthly")
	if err != nil {
		return result(nil, err)
	}
	if len(r.Result) > 0 {
		return ok(json.RawMessage(r.Result))
	}
	if err = c.Err(); err != nil {
		return output{}, err
	}
	v, opErr := run(c, key)
	var data []byte
	if opErr == nil {
		data, err = json.Marshal(v)
		if err != nil {
			return output{}, unavailable()
		}
	}
	if err = p.Ledger.Finish(ctx, c, r, data); err != nil {
		return result(nil, err)
	}
	return result(v, opErr)
}

func scope(a Account) string { return digest(a.Subscription, strconv.FormatInt(a.Period, 10)) }

// terms binds every order field the provider receives, so a receipt replays only the
// exact commercial terms that produced it; changed terms are a new operation.
func terms(o Order) string {
	opt := func(v *int64) string {
		if v == nil {
			return "-"
		}
		return strconv.FormatInt(*v, 10)
	}
	trial := "-"
	if o.Trial != nil {
		trial = strconv.Itoa(*o.Trial)
	}
	return digest(o.Price, o.Promotion, o.Currency, trial, strconv.FormatBool(o.Now), strconv.FormatBool(o.FirstYear),
		opt(o.Proration), opt(o.Due), strconv.FormatInt(o.Amount, 10))
}
func playRefused() (output, error) {
	return output{Status: 409, Reason: refused, Body: object{"detail": "Subscribe with Google Play in the app.", "code": "use_google_play"}}, nil
}

const noSub = "No active Stripe subscription found."
const prepaidDetail = "Your prepaid plan ends on its own and nothing will be charged. It can't be changed until it ends."
const managed = "Your Omi Pro subscription is billed through Google Play. Manage or cancel it in Google Play: https://play.google.com/store/account/subscriptions"

func (p Ports) checkout(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	o, err := readOrder(in, "checkout")
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Flags.PlayClient || a.Provider == "play" {
		return playRefused()
	}
	if err = p.validatePrice(o.Price); err != nil {
		return output{}, err
	}
	if strings.EqualFold(strings.TrimSpace(o.Promotion), "new_owner_offer") {
		if p.ownerState(a)["state"] != "open" {
			return output{}, fail(400, "This offer has ended.")
		}
		if o.Price != p.OwnerPrice || o.Trial != nil {
			return output{}, fail(400, "This offer is for the yearly plan, starting today.")
		}
	}
	if o.Currency != "" && !strings.EqualFold(o.Currency, a.Flags.Currency) {
		return output{}, fail(400, "Prices have changed. Please reopen the plan page.")
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	s, err := p.Stripe.Checkout(ctx, c, BillingCommand{Key: c.Operation("checkout"), Account: a, Order: o})
	if err == nil && ((s.Status == "reactivated" && (s.Message == "" || s.Next == 0)) || (s.Status != "reactivated" && (s.URL == "" || s.ID == ""))) {
		return output{}, unavailable()
	}
	return result(s, err)
}

func (p Ports) upgrade(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	o, err := readOrder(in, "upgrade")
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Flags.PlayClient || a.Provider == "play" {
		return playRefused()
	}
	if a.Subscription == "" {
		return output{}, fail(400, "No active Stripe subscription found to upgrade.")
	}
	if a.Prepaid {
		return output{}, fail(409, prepaidDetail)
	}
	if err = p.validatePrice(o.Price); err != nil {
		return output{}, err
	}
	if a.Free() {
		return output{}, fail(400, "Can only upgrade paid plan subscriptions.")
	}
	if o.FirstYear && !o.Now || o.Now && (o.Proration == nil || o.Due == nil) {
		return output{}, fail(409, "Please refresh the upgrade preview.")
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	return p.once(ctx, c, "upgrade", digest(scope(a), terms(o)), func(c apix.Call, key string) (any, error) {
		return p.Stripe.Upgrade(ctx, c, BillingCommand{Key: key, Account: a, Order: o})
	})
}

func (p Ports) cancel(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	o, err := readOrder(in, "cancel")
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Provider == "play" {
		return output{}, fail(409, managed)
	}
	if a.Subscription == "" {
		return output{}, fail(400, noSub)
	}
	if a.Prepaid {
		return output{}, fail(409, prepaidDetail)
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	// Reactivation advances the persisted renewal revision even within a period.
	// Keep the original key for subscriptions without a renewal projection.
	identity := scope(a)
	if a.RenewalRevision != "" {
		identity = digest(identity, a.RenewalRevision)
	}
	return p.once(ctx, c, "cancel", identity, func(c apix.Call, key string) (any, error) {
		message, e := p.Stripe.Cancel(ctx, c, BillingCommand{Key: key, Account: a, Order: o})
		return object{"status": "ok", "message": message}, e
	})
}

func (p Ports) monthly(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	o, err := readOrder(in, "monthly")
	if err != nil {
		return output{}, err
	}
	if err = p.validatePrice(o.Price); err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Flags.PlayClient || a.Provider == "play" {
		return playRefused()
	}
	if !strings.HasPrefix(a.Subscription, "sub_") || a.Prepaid {
		return output{}, fail(409, "Switching to monthly is not available for this subscription.")
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	return p.once(ctx, c, "monthly", digest(scope(a), terms(o)), func(c apix.Call, key string) (any, error) {
		e := p.Stripe.Monthly(ctx, c, BillingCommand{Key: key, Account: a, Order: o})
		return object{"status": "switched", "message": "You're on monthly now."}, e
	})
}

func (p Ports) portal(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if a.Provider == "play" {
		if p.PlayManagementURL == "" {
			return output{}, unavailable()
		}
		return ok(object{"url": p.PlayManagementURL})
	}
	if a.Prepaid {
		return output{}, fail(409, prepaidDetail)
	}
	if a.Customer == "" && a.Subscription == "" {
		return output{}, fail(400, "No Stripe customer found. Please create a subscription first.")
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	url, err := p.Stripe.Portal(ctx, c, BillingCommand{Key: c.Operation("portal"), Account: a})
	return result(object{"url": url}, err)
}

func (p Ports) promo(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	value, err := code(in)
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	if value == "" {
		return output{}, fail(400, "Invalid or expired code.")
	}
	if a.Subscription == "" {
		return output{}, fail(400, "Start your plan first, then redeem your code.")
	}
	return p.once(ctx, c, "promo", digest(a.Subscription, value), func(c apix.Call, key string) (any, error) {
		discount, e := p.Stripe.Redeem(ctx, c, key, value)
		var problem *ProviderError
		if e != nil && !errors.As(e, &problem) {
			return nil, fail(502, "Could not apply this code. Please try again.")
		}
		return discount, e
	})
}

func (p Ports) prepaid(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	value, err := code(in)
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if !a.Flags.Prepaid && !a.Flags.PlayClient {
		return output{}, fail(404, "Not Found")
	}
	if p.Stripe == nil {
		return output{}, unavailable()
	}
	value = strings.Join(strings.Fields(value), "")
	if value == "" {
		return output{}, fail(400, "invalid_code")
	}
	return p.once(ctx, c, "prepaid", value, func(c apix.Call, key string) (any, error) {
		if !a.Free() && a.Period > p.Clock.Now().Unix() {
			return nil, fail(409, "has_plan")
		}
		return p.Stripe.Prepay(ctx, c, key, value)
	})
}

func (p Ports) validatePrice(price string) error {
	if strings.TrimSpace(price) == "" {
		return fail(400, "price_id is required")
	}
	if p.Prices == nil {
		return unavailable()
	}
	if !p.Prices[price] {
		return fail(400, "Unknown price_id")
	}
	return nil
}
