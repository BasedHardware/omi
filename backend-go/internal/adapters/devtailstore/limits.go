package devtailstore

import (
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Take charges a custom developer bucket. Increment and expiry share one Redis
// operation so a lost connection cannot leave an unbounded counter.
func (s *Store) Take(ctx context.Context, c apix.Call, limit apix.RateLimit) error {
	if err := c.Err(); err != nil {
		return err
	}
	const script = `
local n = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {n, ttl}`
	key := c.Principal().RateKey
	if key == "" {
		return devtail.Refuse(403, "Missing API key identity")
	}
	unavailable := devtail.Refuse(503, "Rate limiter unavailable")
	if s.Redis == nil {
		return unavailable
	}
	result, err := s.Redis.Do(ctx, "EVAL", script, "1", "rl:"+limit.Name+":"+key, strconv.Itoa(int(limit.Window/time.Second)))
	if err != nil || len(result.Items) != 2 {
		return unavailable
	}
	if result.Items[0].Int <= int64(limit.Max) {
		return nil
	}
	retry := strconv.FormatInt(result.Items[1].Int, 10)
	return &apix.Error{Status: 429,
		Reason: apix.ReasonRateLimited,
		Detail: "Rate limit exceeded. Try again in " + retry + "s.",
		Header: map[string]string{"X-RateLimit-Limit": strconv.Itoa(limit.Max), "X-RateLimit-Remaining": "0", "Retry-After": retry}}
}
