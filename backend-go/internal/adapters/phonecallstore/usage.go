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

// reserveScript applies rules.Reserved and publishes the result in one Redis command.
// A retry must never see a provisional success while the counter is over the limit.
// KEYS[2] is absent for requests without a CallSid.
const reserveScript = `
if KEYS[2] then
  local answer = redis.call('GET', KEYS[2])
  if answer then return answer == ARGV[4] and 1 or 0 end
end
local used = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
local limit = tonumber(ARGV[1])
local granted = limit > 0 and used <= limit
if not granted then redis.call('DECR', KEYS[1]) end
if KEYS[2] then
  redis.call('SET', KEYS[2], granted and ARGV[4] or ARGV[5], 'EX', ARGV[3])
end
return granted and 1 or 0
`

// Reserve spends one monthly slot or replays the decision for this call.
func (u *Usage) Reserve(ctx context.Context, call apix.Call, callSID string, limit int64, now time.Time) (bool, error) {
	if err := call.Err(); err != nil {
		return false, err
	}
	key := rules.UsageKey(call.Tenant(), now)
	args := []string{"EVAL", reserveScript, "1", key}
	if callSID != "" {
		args = []string{"EVAL", reserveScript, "2", key, rules.CallReservationKey(callSID)}
	}
	args = append(args, strconv.FormatInt(limit, 10), strconv.FormatInt(int64(rules.UsageTTL/time.Second), 10),
		strconv.FormatInt(int64(rules.CallReservationTTL/time.Second), 10), rules.CallReserved, rules.CallRefused)
	answer, err := u.redis.Do(ctx, args...)
	return answer.Int == 1, err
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
