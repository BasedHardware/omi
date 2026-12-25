package rules

import "math"

// LimitKey is the Redis key of a rate counter (backend/database/redis_db.py:1222).
func LimitKey(policy, key string) string { return "rl:" + policy + ":" + key }

// EffectiveMax is the maximum a policy serves after the operator's boost
// (get_effective_limit, backend/utils/rate_limit_config.py:342-353): the base for an exempt
// policy, else max(1, int(base * boost)), truncating as Python's int() does.
// A product past int64 (or NaN) clamps to math.MaxInt64 instead of wrapping negative,
// where max(1, ...) would turn an enormous Python limit into one request.
func EffectiveMax(base int, boost float64, exempt bool) int64 {
	if exempt {
		return int64(base)
	}
	product := float64(base) * boost
	if !(product < math.MaxInt64) {
		return math.MaxInt64
	}
	return max(1, int64(product))
}

// LimitDecision is what the limiter's count means for one request.
type LimitDecision struct {
	Allowed bool
	// Remaining is how many more requests the window admits.
	Remaining int64
	// RetryAfter is the seconds until the window ends; zero when allowed.
	RetryAfter int64
}

// Decide turns the counter's value after this request, and the window's remaining
// lifetime, into a decision (check_rate_limit, backend/database/redis_db.py:1228-1231).
// The request that takes the count to exactly the maximum is the last one allowed.
func Decide(current, ttlSeconds, maximum int64) LimitDecision {
	decision := LimitDecision{Allowed: current <= maximum, Remaining: max(0, maximum-current)}
	if !decision.Allowed {
		decision.RetryAfter = max(0, ttlSeconds)
	}
	return decision
}

// Window is the fixed-window counter the limiter's script keeps in Redis, as a value: the
// model the vector tests replay. The window starts at the first request, counts refused
// requests too, and a counter that lost its expiry gets a fresh one.
type Window struct {
	// Count is the counter's value; zero means the key does not exist.
	Count int64
	// ExpiresAt is the second the key expires; zero means no expiry is set.
	ExpiresAt int64
}

// Hit replays one run of the script at second now for a window of the given length and
// returns the new state with the script's two results.
func (w Window) Hit(now, windowSeconds int64) (next Window, current, ttl int64) {
	if w.Count > 0 && w.ExpiresAt != 0 && now >= w.ExpiresAt {
		w = Window{}
	}
	w.Count++
	if w.Count == 1 || w.ExpiresAt == 0 {
		w.ExpiresAt = now + windowSeconds
	}
	return w, w.Count, w.ExpiresAt - now
}
