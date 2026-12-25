package paymentstailstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"sync/atomic"
	"time"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type providers struct {
	flags                                                         tail.Flags
	promo, retain, prepay, webhook, shop, notice, monthly, claims atomic.Int32
	failFirst, foreign                                            bool
	upgrade                                                       atomic.Int32
	upgradeKeys                                                   sync.Map
	cancelKeys                                                    []string
	noticeFailure                                                 int
}

func (f *providers) Resolve(context.Context, apix.Call, tail.Client) (tail.Flags, error) {
	return f.flags, nil
}

func (*providers) Checkout(_ context.Context, _ apix.Call, cmd tail.BillingCommand) (tail.Session, error) {
	return tail.Session{ID: cmd.Order.Price, URL: "https://checkout.invalid"}, nil
}

func (f *providers) Upgrade(_ context.Context, _ apix.Call, cmd tail.BillingCommand) (tail.PlanResult, error) {
	f.upgrade.Add(1)
	f.upgradeKeys.Store(cmd.Key, cmd.Order)
	return tail.PlanResult{Status: "upgraded", Subscription: json.RawMessage(`{"plan":"pro"}`)}, nil
}

func (f *providers) Cancel(_ context.Context, _ apix.Call, cmd tail.BillingCommand) (string, error) {
	f.cancelKeys = append(f.cancelKeys, cmd.Key)
	return "cancelled", nil
}

func (f *providers) Monthly(_ context.Context, _ apix.Call, cmd tail.BillingCommand) error {
	if cmd.Order.Amount != 100 || cmd.Key == "" {
		return errors.New("unbound quote")
	}
	f.monthly.Add(1)
	return nil
}

func (*providers) Portal(context.Context, apix.Call, tail.BillingCommand) (string, error) {
	return "https://portal.invalid", nil
}

func (*providers) Countries(context.Context, apix.Call) ([]tail.Country, error) {
	return []tail.Country{{ID: "US", Name: "United States"}}, nil
}

func (*providers) Onboarded(context.Context, apix.Call, string) (bool, error) { return true, nil }
func (*providers) Link(context.Context, apix.Call, string, string, string) (tail.Link, error) {
	return tail.Link{Account: "acct_1", URL: "https://link.invalid"}, nil
}

func (f *providers) Purchases(_ context.Context, c apix.Call, app string) ([]tail.AppSubscription, error) {
	uid := c.Tenant()
	if f.foreign {
		uid = "other"
	}
	s := tail.AppSubscription{Owner: uid, App: app, ID: "sub_app", Status: "active"}
	return []tail.AppSubscription{s, s}, nil
}

func (*providers) CancelApp(_ context.Context, _ apix.Call, _, id string) (tail.AppSubscription, error) {
	return tail.AppSubscription{ID: id, Scheduled: true}, nil
}

func (f *providers) Retain(context.Context, apix.Call, tail.BillingCommand) (tail.Retention, error) {
	f.retain.Add(1)
	return tail.Retention{Eligible: true, Percent: 20}, nil
}

func (*providers) CancelFlow(context.Context, apix.Call, tail.BillingCommand, bool) (tail.Terms, error) {
	return tail.Terms{Arm: "offer", Extension: 7}, nil
}

func (f *providers) Redeem(_ context.Context, _ apix.Call, key, value string) (tail.Discount, error) {
	if key == "" || value != "SAVE" {
		return tail.Discount{}, errors.New("bad code")
	}
	f.promo.Add(1)
	return tail.Discount{Status: "applied"}, nil
}

func (f *providers) Prepay(context.Context, apix.Call, string, string) (tail.Prepaid, error) {
	f.prepay.Add(1)
	return tail.Prepaid{Status: "redeemed", Months: 3}, nil
}

func (*providers) VerifyStripe(raw []byte, sig string, connect bool, _ time.Time) (tail.Evidence, error) {
	if sig != "fixture" || !json.Valid(raw) || connect != (string(raw) == connectPayload) {
		return tail.Evidence{}, errors.New("bad signature")
	}
	return tail.Evidence{ID: "evt_1", Owner: uid}, nil
}

func (f *providers) ApplyStripe(_ context.Context, _ apix.Call, key string, _ tail.StripeEvent) error {
	if f.webhook.Add(1) == 1 && f.failFirst {
		return errors.New("transient")
	}
	if key == "" {
		return errors.New("no key")
	}
	return nil
}

func (*providers) VerifyAndBind(_ context.Context, _ apix.Call, _, token, _ string) (tail.Purchase, error) {
	if token == "other" {
		return tail.Purchase{}, &tail.ProviderError{Status: 409, Detail: "purchase_owned_elsewhere", Message: "Already owned"}
	}
	return tail.Purchase{Status: "active"}, nil
}

func (f *providers) Notification(context.Context, apix.Call, string, json.RawMessage) (string, error) {
	if f.notice.Add(1) == 1 && f.noticeFailure != 0 {
		return "", &tail.ProviderError{Status: f.noticeFailure, Detail: "provider refusal"}
	}
	return "test", nil
}

func (*providers) Reconcile(context.Context, apix.Call) (map[string]int, error) {
	return map[string]int{"checked": 2}, nil
}

func (*providers) Send(_ context.Context, _ apix.Call, r tail.Reminder) error {
	if r.Key == "" || r.Owner != uid {
		return errors.New("unexpected push")
	}
	return nil
}

func (*providers) Snapshot(_ context.Context, _ apix.Call, preview bool) (tail.Snapshot, error) {
	s := tail.Snapshot{Enabled: true, Qualified: 2}
	if preview {
		v := "preview"
		s.Reason = &v
	}
	return s, nil
}

func (f *providers) Claim(context.Context, apix.Call, string) (tail.Snapshot, error) {
	f.claims.Add(1)
	return tail.Snapshot{Enabled: true, Claimed: 2}, nil
}

func (*providers) Attribute(context.Context, apix.Call, string, string) (string, error) {
	return "https://shop.invalid", nil
}

func (*providers) VerifyShop(_ []byte, h tail.ShopHeaders) (tail.Evidence, error) {
	if h.MAC != "fixture" {
		return tail.Evidence{}, errors.New("bad shop")
	}
	return tail.Evidence{ID: "evt_1", Owner: uid}, nil
}

func (f *providers) Settle(context.Context, apix.Call, string, []byte) (string, error) {
	f.shop.Add(1)
	return "settled", nil
}

func (*providers) Revision() int { return 42 }

func (*providers) Plans(context.Context, apix.Call, tail.Storefront) (json.RawMessage, error) {
	return json.RawMessage(`{"schema_version":2,"show_subscription_ui":true}`), nil
}
