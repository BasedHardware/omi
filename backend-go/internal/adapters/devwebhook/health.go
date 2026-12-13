package devwebhook

import (
	"bytes"
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/webhookkeys"
)

// Redis health and dead-letter state, from backend/database/webhook_health.py.
const (
	healthTTL        = 7 * 24 * time.Hour
	failureThreshold = 100
	dlqTTL           = 7 * 24 * time.Hour
	dlqMax           = 100
)

// recordFailureScript is _DEV_RECORD_FAILURE_LUA, byte for byte: it counts a failure and
// returns 1 only on the call that crosses the threshold.
const recordFailureScript = `
local key = KEYS[1]
local now_ts = ARGV[1]
local status = ARGV[2]
local error_msg = ARGV[3]
local ttl = tonumber(ARGV[4])
local threshold = tonumber(ARGV[5])

local already_disabled = redis.call('HGET', key, 'disabled')
if already_disabled == '1' then
    return 0
end

local count = redis.call('HINCRBY', key, 'failure_count', 1)
redis.call('HSET', key,
    'last_failure_at', now_ts,
    'last_status', status,
    'last_error', error_msg)
redis.call('EXPIRE', key, ttl)

if count >= threshold then
    redis.call('HSET', key, 'disabled', '1')
    return 1
end
return 0
`

func healthKey(uid string, hook Webhook) string {
	return webhookkeys.HealthKey(uid, webhookkeys.Kind(hook))
}

func seconds(d time.Duration) string { return strconv.FormatInt(int64(d/time.Second), 10) }

// recordSuccess is record_dev_webhook_success. Python swallows a Redis failure here; so does
// this, counting it as a health write error.
func (w *Webhooks) recordSuccess(ctx context.Context, uid string, hook Webhook) {
	key := healthKey(uid, hook)
	now := strconv.FormatInt(w.clock.Now().Unix(), 10)
	if _, err := w.redis.Do(ctx, "HSET", key, "failure_count", "0", "last_failure_at", "", "last_success_at", now,
		"last_status", "200", "last_error", "", "disabled", "0"); err != nil {
		w.obs.Attempt(hook, "health_write_error")
		return
	}
	if _, err := w.redis.Do(ctx, "EXPIRE", key, seconds(healthTTL)); err != nil {
		w.obs.Attempt(hook, "health_write_error")
	}
}

// recordFailure is record_dev_webhook_failure. It reports true only on the failure that
// crosses the auto-disable threshold. A Redis failure reports false, as Python's does.
func (w *Webhooks) recordFailure(ctx context.Context, uid string, hook Webhook, status int, cause string) bool {
	v, err := w.redis.Do(ctx, "EVAL", recordFailureScript, "1", healthKey(uid, hook),
		strconv.FormatInt(w.clock.Now().Unix(), 10), strconv.Itoa(status), truncateRunes(cause, 200),
		seconds(healthTTL), strconv.Itoa(failureThreshold))
	if err != nil {
		w.obs.Attempt(hook, "health_write_error")
		return false
	}
	return v.Int == 1
}

// disable is _handle_dev_webhook_disable for a crossed threshold: toggle the webhook off in
// Redis, then tell the user.
func (w *Webhooks) disable(ctx context.Context, uid string, hook Webhook) error {
	if _, err := w.redis.Do(ctx, "SET", webhookStatusKey(uid, hook), "false"); err != nil {
		return err
	}
	return w.notify.Notify(ctx, uid, "Developer Webhook Auto-Disabled",
		"Your "+string(hook)+" webhook has been auto-disabled after "+strconv.Itoa(failureThreshold)+
			" consecutive failures. Please fix your endpoint and re-enable it from developer settings.")
}

// deadLetter is enqueue_dev_webhook_dlq: the newest 100 failed deliveries per uid for
// manual replay, kept 7 days. The entry is json.dumps(entry, separators=(',', ':')).
func (w *Webhooks) deadLetter(ctx context.Context, d delivery, idempotencyKey string, status int, cause string) {
	var entry bytes.Buffer
	entry.WriteString(`{"webhook_name":` + pyStr(d.hook.pythonName()))
	entry.WriteString(`,"webhook_url":` + pyStr(truncateRunes(d.target, 500)))
	entry.WriteString(`,"status_code":` + strconv.Itoa(status))
	entry.WriteString(`,"error":` + pyStr(truncateRunes(cause, 500)))
	entry.WriteString(`,"idempotency_key":` + pyStr(idempotencyKey))
	entry.WriteString(`,"payload":`)
	if d.dlqPayload == nil {
		entry.WriteString("null")
	} else {
		entry.Write(d.dlqPayload)
	}
	entry.WriteString(`,"failed_at":` + pyStr(isoformat(w.clock.Now())) + "}")
	key := webhookkeys.DLQKey(d.uid)
	for _, args := range [][]string{
		{"LPUSH", key, entry.String()}, {"LTRIM", key, "0", strconv.Itoa(dlqMax - 1)}, {"EXPIRE", key, seconds(dlqTTL)},
	} {
		if _, err := w.redis.Do(ctx, args...); err != nil {
			w.obs.Attempt(d.hook, "dlq_write_error")
			return
		}
	}
}

// isoformat is datetime.now(timezone.utc).isoformat(): microseconds only when non-zero.
func isoformat(t time.Time) string {
	t = t.UTC()
	if t.Nanosecond()/1000 == 0 {
		return t.Format("2006-01-02T15:04:05") + "+00:00"
	}
	return t.Format("2006-01-02T15:04:05.000000") + "+00:00"
}
