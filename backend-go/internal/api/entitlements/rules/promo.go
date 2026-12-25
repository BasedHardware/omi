package rules

import (
	"errors"
	"math"
	"time"
)

// ErrPromo reports a prepaid grant whose clock Python cannot read either.
var ErrPromo = errors.New("entitlements: malformed prepaid grant")

// PromoFloor is config/subscription_promo.py effective_promo_subscription_payload: sub while it
// gives paid access, else the current grant stored in users/{uid}.subscription_promo, else sub.
func PromoFloor(sub Subscription, raw any, now time.Time) (Subscription, error) {
	promo, ok := raw.(map[string]any)
	if !ok || len(promo) == 0 || activePaid(sub, now) {
		return sub, nil
	}
	if status := promo["status"]; status != nil && status != "active" {
		return sub, nil
	}
	plan, ok := promo["plan"].(string)
	if !ok || PhoneProfile(plan) != "paid" {
		return sub, nil
	}
	expires, ok, err := grantClock(promo["expires_at"])
	if err != nil || !ok {
		return sub, err
	}
	granted, dated, err := grantClock(promo["granted_at"])
	if err != nil || promo["granted_at"] != nil && !dated {
		return sub, err
	}
	if dated && float64(granted) > seconds(now) || float64(expires) <= seconds(now) {
		return sub, nil
	}
	return Subscription{Plan: plan, Active: true, End: &expires}, nil
}

// activePaid is has_active_paid_access on the parsed row: a missing or zero end is not paid.
func activePaid(sub Subscription, now time.Time) bool {
	return sub.Plan != Basic && sub.Active && sub.End != nil && *sub.End != 0 && float64(*sub.End) >= seconds(now)
}

// grantClock is _parse_timestamp: positive whole seconds, ok false otherwise. int() of a
// non-finite float raises in Python, so it is malformed here.
func grantClock(value any) (ts int64, ok bool, err error) {
	switch v := value.(type) {
	case time.Time:
		ts = v.Unix()
	case int64:
		ts = v
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return 0, false, ErrPromo
		}
		ts = int64(v)
	}
	return ts, ts > 0, nil
}

func seconds(t time.Time) float64 { return float64(t.UnixNano()) / 1e9 }
