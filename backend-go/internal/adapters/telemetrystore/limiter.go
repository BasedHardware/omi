package telemetrystore

import (
	"context"
	"errors"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// reserveScript is _RATE_LIMIT_RESERVE_LUA (backend/database/redis_db.py), unchanged: both
// runtimes spend from one counter, so they must run one script. A refused reservation does
// not count.
const reserveScript = `
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local current = tonumber(redis.call('GET', key) or '0')
local ttl = redis.call('TTL', key)
if current >= limit then
    if ttl < 0 then
        redis.call('EXPIRE', key, window)
        ttl = window
    end
    return {0, current, ttl}
end
current = redis.call('INCR', key)
if current == 1 or ttl < 0 then
    redis.call('EXPIRE', key, window)
    ttl = window
end
if ARGV[3] then
    local now = redis.call('TIME')
    local expires_at = now[1] * 1000 + math.floor(now[2] / 1000) + redis.call('PTTL', key)
    return {1, current, ttl, expires_at}
end
return {1, current, ttl}
`

// The fleet limit: twelve beacons per owner per hour, key rl:telemetry:fleet:{uid}
// (backend/routers/fleet_telemetry.py:33).
const (
	fleetKeyPrefix = "rl:telemetry:fleet:"
	fleetWindow    = "3600"
	fleetLimit     = "12"
)

// Limiter is the fleet beacon limiter on Redis.
type Limiter struct {
	redis *redisx.Client
}

// NewLimiter returns the limiter. client may be nil, which is how apid builds the unit when
// it only prints its routes: a reservation then reports the limiter unavailable, and the
// route refuses.
func NewLimiter(client *redisx.Client) *Limiter {
	return &Limiter{redis: client}
}

// Reserve runs the reservation script for the call's tenant.
func (l *Limiter) Reserve(ctx context.Context, call apix.Call) (telemetry.FleetAdmission, error) {
	if err := call.Err(); err != nil {
		return telemetry.FleetAdmission{}, err
	}
	if l.redis == nil {
		return telemetry.FleetAdmission{}, fmt.Errorf("%w: the limiter has no Redis client", telemetry.ErrUnavailable)
	}
	reply, err := l.redis.Do(ctx, "EVAL", reserveScript, "1", fleetKeyPrefix+call.Tenant(), fleetWindow, fleetLimit)
	if err != nil {
		return telemetry.FleetAdmission{}, fmt.Errorf("%w: %w", telemetry.ErrUnavailable, err)
	}
	if len(reply.Items) < 3 {
		return telemetry.FleetAdmission{}, fmt.Errorf("%w: limiter reply has %d items", telemetry.ErrUnavailable, len(reply.Items))
	}
	return telemetry.FleetAdmission{Allowed: reply.Items[0].Int == 1, RetryAfter: int(max(0, reply.Items[2].Int))}, nil
}

// ProductSender delivers one product event to the analytics vendor. operation is the
// request's stable id for the event, so a retried request is not counted twice.
type ProductSender func(ctx context.Context, operation string, receipt telemetry.FeedbackReceipt) error

// ProductEvents sends "Product Feedback Submitted", best effort, and counts the outcome.
// With no sender configured the event is counted as not_configured and dropped.
type ProductEvents struct {
	send    ProductSender
	metrics *Metrics
}

// NewProductEvents returns the port. send may be nil.
func NewProductEvents(send ProductSender, metrics *Metrics) (*ProductEvents, error) {
	if metrics == nil {
		return nil, errors.New("telemetrystore: product events need the metrics")
	}
	return &ProductEvents{send: send, metrics: metrics}, nil
}

// FeedbackSubmitted never fails the request.
func (p *ProductEvents) FeedbackSubmitted(ctx context.Context, call apix.Call, receipt telemetry.FeedbackReceipt) {
	switch {
	case p.send == nil:
		p.metrics.product.WithLabelValues("not_configured").Inc()
	case p.send(ctx, call.Operation("feedback-product-event"), receipt) != nil:
		p.metrics.product.WithLabelValues("failed").Inc()
	default:
		p.metrics.product.WithLabelValues("sent").Inc()
	}
}

// NoNotices is the Notices port until the flags unit provides the maintenance_notice rule
// (docs/ports/telemetry/requests/omi-flags-port.md): the rule is off for everyone, which
// is also what Python does when the flag store has no such rule.
type NoNotices struct{}

// Rule reports no rule.
func (NoNotices) Rule(context.Context, apix.Call) (telemetry.NoticeRule, error) {
	return telemetry.NoticeRule{}, nil
}
