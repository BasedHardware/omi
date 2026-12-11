package phonecallstore

import (
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Usage is the free plan's monthly call counter on Redis, under Python's key.
type Usage struct{ redis *redisx.Client }

// NewUsage returns the counter over the Redis the Python backend uses.
func NewUsage(redis *redisx.Client) *Usage { return &Usage{redis: redis} }

// Count returns the month's reserved calls. A missing or unreadable counter is zero, as
// Python reads it.
func (u *Usage) Count(ctx context.Context, call apix.Call, now time.Time) (int64, error) {
	if err := call.Err(); err != nil {
		return 0, err
	}
	raw, ok, err := u.redis.Get(ctx, rules.UsageKey(call.Tenant(), now))
	if err != nil || !ok {
		return 0, err
	}
	if count, parseErr := strconv.ParseInt(raw, 10, 64); parseErr == nil {
		return count, nil
	}
	return 0, nil
}

// Reserve spends one of the month's slots for the call. The call is marked first, so a
// repeated request for the same call gets the first answer and spends nothing.
func (u *Usage) Reserve(ctx context.Context, call apix.Call, callSID string, limit int64, now time.Time) (bool, error) {
	if err := call.Err(); err != nil {
		return false, err
	}
	mark := rules.CallReservationKey(callSID)
	if callSID != "" {
		first, err := u.redis.SetNX(ctx, mark, rules.CallReserved, rules.CallReservationTTL)
		if err != nil {
			return false, err
		}
		if !first {
			answer, ok, err := u.redis.Get(ctx, mark)
			return ok && answer == rules.CallReserved, err
		}
	}
	key := rules.UsageKey(call.Tenant(), now)
	usedAfter, err := u.redis.Incr(ctx, key)
	if err != nil {
		return false, err
	}
	if _, err := u.redis.Expire(ctx, key, rules.UsageTTL); err != nil {
		return false, err
	}
	if rules.Reserved(usedAfter, limit) {
		return true, nil
	}
	if _, err := u.redis.Do(ctx, "DECR", key); err != nil {
		return false, err
	}
	if callSID != "" {
		if err := u.redis.SetEX(ctx, mark, rules.CallRefused, rules.CallReservationTTL); err != nil {
			return false, err
		}
	}
	return false, nil
}

// Holds reports whether the call was given a slot by an earlier request.
func (u *Usage) Holds(ctx context.Context, call apix.Call, callSID string) (bool, error) {
	if err := call.Err(); err != nil {
		return false, err
	}
	answer, ok, err := u.redis.Get(ctx, rules.CallReservationKey(callSID))
	return ok && answer == rules.CallReserved, err
}

// UnportedPlans is the Entitlements port until the billing unit's adapter exists. It
// refuses every request: who gets a paid feature is not decided by a second copy of the
// subscription rules (docs/ports/phone-calls/requests/entitlements-port.md).
type UnportedPlans struct{}

// Plan returns phonecalls.ErrPlansUnported.
func (UnportedPlans) Plan(context.Context, apix.Call) (rules.Plan, error) {
	return rules.Plan{}, phonecalls.ErrPlansUnported
}
