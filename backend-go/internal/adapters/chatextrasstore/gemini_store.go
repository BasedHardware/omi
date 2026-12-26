package chatextrasstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// GeminiStore is scoped to the desktop project and a pinned Vertex order.
type GeminiStore struct {
	*Store
	Project        string
	TargetLocation string
}

// ProxyPlan provisions the Free plan for generation only.
func (s GeminiStore) ProxyPlan(ctx context.Context, c apix.Call, provision bool) (string, error) {
	ref, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return "", err
	}
	var user row
	err = s.DB.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		user = row{}
		if _, e := tx.Get(ref, &user); e != nil {
			return e
		}
		if !provision {
			return nil
		}
		raw, exists := user["subscription"]
		sub := value[row](raw)
		switch {
		case !exists:
			sub = row{"plan": "basic", "status": "active", "cancel_at_period_end": false, "current_period_end": nil, "current_period_start": nil, "current_price_id": nil, "deprecated": false, "deprecation_message": nil, "stripe_subscription_id": nil}
		case sub["plan"] == "free":
			sub["plan"] = "basic"
			return tx.Update(ref, row{"subscription": sub})
		default:
			return nil
		}
		user["subscription"] = sub
		return tx.Merge(ref, row{"subscription": sub})
	})
	if err != nil {
		return "", err
	}
	subscription, err := rules.ParseSubscription(user, false)
	if err != nil {
		if provision {
			return "unidentified", nil
		}
		return "", err
	}
	now := s.Clock.Now()
	if promo := promoPlan(value[row](user["subscription_promo"]), now); promo != "" && (subscription.Plan == "basic" || !subscription.Active || subscription.End != nil && time.Unix(*subscription.End, 0).Before(now)) {
		return promo, nil
	}
	plan, err := subscription.ValidPlan(now, nil)
	if err != nil {
		return "", err
	}
	if plan == "" {
		plan = "basic"
	}
	return plan, nil
}

// TaskEligible caches the single completed-item lookup independently of metering.
func (s GeminiStore) TaskEligible(ctx context.Context, c apix.Call) bool {
	key := "screen_task:eligible:" + c.Tenant()
	raw, hit, err := s.Redis.Get(ctx, key)
	if err != nil {
		return true
	}
	if hit {
		return raw == "1"
	}
	root, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return false
	}
	var completed bool
	err = s.DB.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		found, e := tx.HasChildMatching(root, "action_items", docstore.Filter{Field: "completed", Operator: "==", Value: true})
		completed = found
		return e
	})
	ttl := 12 * time.Hour
	if err != nil {
		completed = true
		ttl = 10 * time.Minute
	}
	flag := "0"
	if completed {
		flag = "1"
	}
	if c.Err() == nil {
		if e := s.Redis.SetEX(ctx, key, flag, ttl); e != nil {
			return completed
		}
	}
	return completed
}

func promoPlan(grant row, now time.Time) string {
	stamp := func(v any) int64 {
		switch n := v.(type) {
		case time.Time:
			return n.Unix()
		case int64:
			return n
		case float64:
			return int64(n)
		}
		return 0
	}
	if grant["status"] != nil && grant["status"] != "active" || stamp(grant["expires_at"]) <= now.Unix() {
		return ""
	}
	if at := stamp(grant["granted_at"]); grant["granted_at"] != nil && (at <= 0 || at > now.Unix()) {
		return ""
	}
	switch plan := value[string](grant["plan"]); plan {
	case "architect", "operator", "plus", "unlimited", "unlimited_v2":
		return plan
	}
	return ""
}
