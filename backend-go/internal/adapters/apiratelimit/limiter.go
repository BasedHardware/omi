// Package apiratelimit is the HTTP shell's rate limiter over Redis. It keeps the counters
// the Python backend keeps, in the same keys, with the same script, so Python and Go
// replicas serving one policy during a ramp spend one budget.
//
// The adapter counts; it does not decide. apix/rules.Decide turns the count into allow or
// refuse, and the route's RateLimit.Outage decides what an unreachable Redis means.
package apiratelimit

import (
	"context"
	"errors"
	"math"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Script is the text of _RATE_LIMIT_LUA (backend/database/redis_db.py:1141-1154), byte for
// byte: one atomic INCR that sets the window's expiry on the first hit and heals a key that
// lost it. TestScriptIsPythonsScript compares it with the Python source.
const Script = `
local key = KEYS[1]
local window = tonumber(ARGV[1])
local current = redis.call('INCR', key)
if current == 1 then
    redis.call('EXPIRE', key, window)
end
local ttl = redis.call('TTL', key)
if ttl < 0 then
    redis.call('EXPIRE', key, window)
    ttl = window
end
return {current, ttl}
`

// Config holds the operator's three knobs, which Python reads from the environment at
// import (backend/utils/rate_limit_config.py:47-48,85). The binary reads them once.
type Config struct {
	// Boost multiplies every non-exempt policy's maximum (RATE_LIMIT_BOOST). 1 is no boost.
	// It must be set: zero is refused, because a forgotten field would otherwise cut every
	// limit to one request per window.
	Boost float64
	// BoostExempt names the policies the boost never touches (RATE_LIMIT_BOOST_EXEMPT).
	BoostExempt []string
	// Shadow counts and reports refusals without enforcing them (RATE_LIMIT_SHADOW_MODE).
	Shadow bool
}

// DefaultBoostExempt returns Python's default RATE_LIMIT_BOOST_EXEMPT policies
// (backend/utils/rate_limit_config.py). Use it when the environment key is unset.
func DefaultBoostExempt() []string {
	return []string{
		"storefront:plans",
		"import:upload",
		"action_items:list",
		"action_items:list_hot_client",
		"static_map:get",
		"dev:memories",
		"dev:memories_write_burst",
		"dev:conversations",
		"dev:conversations_from_segments",
		"mcp:oauth_url_client",
		"mcp:oauth_url_client_global",
		"screen_task:gate",
		"screen_task:gate_daily",
		"users:budget_choice",
		"conversations:task-presence",
		"google_calendar:selection",
		"diagnostics:chunk-upload",
		"conversations:historical_summary_open",
		"conversations:historical_summary_open_daily",
	}
}

// Limiter implements apix.Limiter.
type Limiter struct {
	redis *redisx.Client
	cfg   Config
}

// New returns the limiter over a Redis client.
func New(client *redisx.Client, cfg Config) (*Limiter, error) {
	if client == nil {
		return nil, errors.New("apiratelimit: a Redis client is required")
	}
	if math.IsNaN(cfg.Boost) || math.IsInf(cfg.Boost, 0) || cfg.Boost <= 0 {
		return nil, errors.New("apiratelimit: Boost must be a finite number above zero; 1 is no boost")
	}
	cfg.BoostExempt = slices.Clone(cfg.BoostExempt)
	return &Limiter{redis: client, cfg: cfg}, nil
}

// Take counts one request against rl:{limit.Name}:{key} and returns the count, the
// window's remaining seconds and the policy's effective maximum. An error means Redis did
// not answer, or answered something that is not the script's reply; nothing is assumed
// about the count then.
func (l *Limiter) Take(ctx context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	window := int64(limit.Window / time.Second)
	reply, err := l.redis.Do(ctx, "EVAL", Script, "1", rules.LimitKey(limit.Name, key), strconv.FormatInt(window, 10))
	if err != nil {
		return apix.Count{}, err
	}
	if !scriptReply(reply) {
		return apix.Count{}, &redisx.CallError{Kind: redisx.KindRejected, Code: "UNEXPECTED"}
	}
	return apix.Count{
		Current:    reply.Items[0].Int,
		TTLSeconds: reply.Items[1].Int,
		Max:        rules.EffectiveMax(limit.Max, l.cfg.Boost, slices.Contains(l.cfg.BoostExempt, limit.Name)),
		Shadow:     l.cfg.Shadow,
	}, nil
}

// scriptReply reports whether a reply is the script's: two integers, the first a count of
// at least one. Anything else is not read as a count.
func scriptReply(reply redisx.Value) bool {
	if len(reply.Items) != 2 {
		return false
	}
	for _, item := range reply.Items {
		if item.Nil || item.Items != nil || item.Str != "" {
			return false
		}
	}
	return reply.Items[0].Int >= 1
}

// Ready reports whether Redis answers, for Server.AddReadiness.
func (l *Limiter) Ready(ctx context.Context) error {
	_, err := l.redis.Do(ctx, "PING")
	return err
}
