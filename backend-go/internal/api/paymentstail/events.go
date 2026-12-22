package paymentstail

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) verify(kind string) apix.SignedVerifier {
	return func(in apix.Input, now time.Time) (apix.Principal, *apix.Error) {
		return p.authenticate(in, now, kind)
	}
}

func (p Ports) authenticate(in apix.Input, now time.Time, kind string) (apix.Principal, *apix.Error) {
	var ev Evidence
	var err error
	bad := &apix.Error{Status: 400, Reason: refused, Detail: "Invalid signature"}
	if kind == "shopify" {
		if p.Campaign == nil {
			return apix.Principal{}, &apix.Error{Status: 503, Reason: refused, Detail: "campaign_disabled"}
		}
		bad.Status = 401
		bad.Detail = "invalid_shopify_event"
		headers := ShopHeaders{
			MAC:       in.Header("X-Shopify-Hmac-Sha256"),
			Shop:      in.Header("X-Shopify-Shop-Domain"),
			Topic:     in.Header("X-Shopify-Topic"),
			WebhookID: in.Header("X-Shopify-Webhook-Id"),
			EventID:   in.Header("X-Shopify-Event-Id"),
		}
		if headers.MAC == "" || len(in.Body) > 1000000 {
			return apix.Principal{}, bad
		}
		ev, err = p.Campaign.VerifyShop(in.Body, headers)
	} else {
		if p.Stripe == nil {
			return apix.Principal{}, &apix.Error{Status: 503, Reason: refused, Detail: "Billing unavailable"}
		}
		if len(in.HeaderValues("Stripe-Signature")) != 1 || in.Header("Stripe-Signature") == "" {
			return apix.Principal{}, bad
		}
		ev, err = p.Stripe.VerifyStripe(in.Body, in.Header("Stripe-Signature"), kind == "connectEvent", now)
		if err == nil && !json.Valid(in.Body) {
			bad.Detail = "Invalid payload"
			return apix.Principal{}, bad
		}
	}
	if err != nil || ev.ID == "" || ev.Owner == "" || strings.Contains(ev.Owner, "/") {
		return apix.Principal{}, bad
	}
	return apix.Principal{Tenant: ev.Owner, RateKey: digest(kind, ev.ID)}, nil
}

func (p Ports) delivery(ctx context.Context, c apix.Call, run func(apix.Call, string) (any, error)) (output, error) {
	principal := c.Principal()
	if principal.Class != apix.AuthSignedToken || principal.RateKey == "" || c.Tenant() == "" {
		return output{}, fail(403, "Forbidden")
	}
	out, err := p.once(ctx, c, "delivery", principal.RateKey, run)
	var refusal *apix.Error
	if errors.As(err, &refusal) && refusal.Status == 409 && refusal.Detail == "A plan change is already in progress." {
		return output{}, unavailable()
	}
	return out, err
}

func (p Ports) stripeEvent(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	return p.delivery(ctx, c, func(c apix.Call, key string) (any, error) {
		var event StripeEvent
		if json.Unmarshal(in.Body, &event) != nil || event.Type == "" || event.ID == "" || digest("stripeEvent", event.ID) != c.Principal().RateKey {
			return nil, fail(400, "Invalid payload")
		}
		success := object{"status": "success"}
		switch event.Type {
		case "customer.subscription.trial_will_end", "checkout.session.completed",
			"customer.subscription.updated", "customer.subscription.deleted", "customer.subscription.created",
			"subscription_schedule.completed", "subscription_schedule.updated", "subscription_schedule.canceled",
			"invoice.voided", "invoice.marked_uncollectible", "invoice.paid", "invoice.payment_succeeded":
			if len(event.Data.Object) == 0 || event.Data.Object[0] != '{' {
				return nil, fail(400, "Invalid payload")
			}
			return success, p.Stripe.ApplyStripe(ctx, c, key, event)
		default:
			return success, nil
		}
	})
}

func (p Ports) connectEvent(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	return p.delivery(ctx, c, func(c apix.Call, _ string) (any, error) {
		var event struct {
			Type string `json:"type"`
			Data struct {
				Object struct {
					Enabled   bool `json:"charges_enabled"`
					Submitted bool `json:"details_submitted"`
					Metadata  struct {
						UID string `json:"uid"`
					} `json:"metadata"`
				} `json:"object"`
			} `json:"data"`
		}
		if json.Unmarshal(in.Body, &event) != nil {
			return nil, fail(400, "Invalid payload")
		}
		account := event.Data.Object
		if event.Type == "account.updated" && account.Enabled && account.Submitted && account.Metadata.UID == c.Tenant() {
			if err := p.Store.Save(ctx, c, Change{Default: "stripe", Auto: true}); err != nil {
				return nil, err
			}
		}
		return object{"status": "success"}, nil
	})
}

func (p Ports) shopify(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	return p.delivery(ctx, c, func(c apix.Call, key string) (any, error) {
		state, err := p.Campaign.Settle(ctx, c, key, in.Body)
		return object{"state": state}, err
	})
}

func (p Ports) purchase(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	fields, err := body(in, false)
	if err != nil {
		return output{}, err
	}
	token, err := text(fields, "purchase_token", 1, 4096)
	if err != nil {
		return output{}, err
	}
	product, err := text(fields, "product_id", 1, 255)
	if err != nil {
		return output{}, err
	}
	if p.Play == nil {
		return output{}, unavailable()
	}
	v, err := p.Play.VerifyAndBind(ctx, c, digest("play", token), token, product)
	if problem, ok := errors.AsType[*ProviderError](err); ok {
		return output{Status: problem.Status, Reason: refused, Body: object{"detail": problem.Detail, "message": problem.Message}}, nil
	}
	if err == nil && v.Status != "active" && v.Status != "inactive" && v.Status != "pending" {
		return output{}, unavailable()
	}
	return result(v, err)
}

func push(in apix.Input) (json.RawMessage, error) {
	fields, err := body(in, false)
	if err != nil {
		return nil, err
	}
	var message struct {
		Data *string `json:"data"`
	}
	if json.Unmarshal(fields["message"], &message) != nil || message.Data == nil {
		return nil, fail(400, "Missing message data")
	}
	data, e := base64.StdEncoding.Strict().DecodeString(*message.Data)
	var v object
	if e != nil || strings.ContainsAny(*message.Data, "\r\n") || json.Unmarshal(data, &v) != nil || v == nil {
		return nil, fail(400, "Malformed message data")
	}
	return data, nil
}

func (p Ports) rtdn(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	data, err := push(in)
	if err != nil {
		return output{}, err
	}
	if p.Play == nil || p.Ledger == nil {
		return output{}, unavailable()
	}
	key := digest("rtdn", string(data))
	r, err := p.Ledger.ClaimPush(ctx, c, key)
	if err != nil {
		return result(nil, err)
	}
	if len(r.Result) > 0 {
		return ok(object{"status": string(r.Result)})
	}
	status, err := p.Play.Notification(ctx, c, key, data)
	if problem, ok := errors.AsType[*ProviderError](err); ok {
		if problem.Status == 408 || problem.Status == 429 || problem.Status >= 500 {
			err = fail(503, problem.Detail)
		} else {
			status, err = problem.Detail, nil
		}
	}
	if err != nil {
		status = ""
	}
	if e := p.Ledger.FinishPush(ctx, c, r, status); e != nil {
		return output{}, unavailable()
	}
	if err != nil {
		return result(nil, err)
	}
	if status == "" {
		return output{}, unavailable()
	}
	return ok(object{"status": status})
}

func (p Ports) reconcile(ctx context.Context, c apix.Call, _ apix.Input) (output, error) {
	if p.Play == nil {
		return output{}, unavailable()
	}
	return result(p.Play.Reconcile(ctx, c))
}
