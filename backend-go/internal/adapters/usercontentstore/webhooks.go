package usercontentstore

import (
	"context"
	"errors"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const healthTTLSeconds = "604800"

func webhookURLKey(owner string, kind usercontent.WebhookType) string {
	return "users:" + owner + ":developer:webhook:WebhookType." + string(kind)
}

func webhookToggleKey(owner string, kind usercontent.WebhookType) string {
	return "users:" + owner + ":developer:webhook_status:WebhookType." + string(kind)
}

func webhookHealthKey(owner string, kind usercontent.WebhookType) string {
	return "dev_webhook_health:" + owner + ":" + string(kind)
}

func configuredTarget(kind usercontent.WebhookType, setting string) string {
	if kind == usercontent.AudioBytes {
		setting, _, _ = strings.Cut(setting, ",")
	}
	return strings.TrimSpace(setting)
}

func (s *SliceBStore) validateWebhookTarget(ctx context.Context, target string) error {
	if target == "" {
		return nil
	}
	u, err := url.Parse(target)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" {
		return usercontent.ErrUnsafeWebhookURL
	}
	if port := u.Port(); port != "" {
		if _, portErr := strconv.ParseUint(port, 10, 16); portErr != nil {
			return usercontent.ErrUnsafeWebhookURL
		}
	}
	if addr, parseErr := netip.ParseAddr(u.Hostname()); parseErr == nil {
		if safehttp.ValidateAddresses([]netip.Addr{addr}) != nil {
			return usercontent.ErrUnsafeWebhookURL
		}
		return nil
	}
	ips, err := s.cfg.Resolver.LookupNetIP(ctx, "ip", u.Hostname())
	if err != nil || safehttp.ValidateAddresses(ips) != nil {
		return usercontent.ErrUnsafeWebhookURL
	}
	return nil
}

func (s *SliceBStore) webhookAdmission(ctx context.Context, c apix.Call) error {
	if err := s.store.docs.FencedRead(ctx, c, c.Tenant(), func(*docstore.Tx) error { return nil }); err != nil {
		return err
	}
	if s.store.cache == nil {
		return usercontent.ErrUnavailable
	}
	return nil
}

// ConfigureWebhook keeps the raw setting and derives the toggle from the
// validated URL, stripping the interval suffix for audio_bytes only.
func (s *SliceBStore) ConfigureWebhook(ctx context.Context, c apix.Call, kind usercontent.WebhookType, setting string) error {
	if err := s.webhookAdmission(ctx, c); err != nil {
		return err
	}
	target := configuredTarget(kind, setting)
	if err := s.validateWebhookTarget(ctx, target); err != nil {
		return err
	}
	return s.writeWebhook(ctx, c, kind, target != "", &setting)
}

// WebhookURL returns the raw setting. An absent key has the same response as an empty URL.
func (s *SliceBStore) WebhookURL(ctx context.Context, c apix.Call, kind usercontent.WebhookType) (string, error) {
	if err := s.webhookAdmission(ctx, c); err != nil {
		return "", err
	}
	raw, _, err := s.store.cache.Get(ctx, webhookURLKey(c.Tenant(), kind))
	return raw, err
}

// ToggleWebhook updates the toggle without reading the URL. Enabling resets health.
func (s *SliceBStore) ToggleWebhook(ctx context.Context, c apix.Call, kind usercontent.WebhookType, enabled bool) error {
	if err := s.webhookAdmission(ctx, c); err != nil {
		return err
	}
	return s.writeWebhook(ctx, c, kind, enabled, nil)
}

// A single EVAL on redisx's pooled connection provides the transaction boundary.
// Check the health type before writing any keys: Redis scripts do not roll back
// a successful command when a later command errors.
const writeWebhookConfig = `
if ARGV[1] == 'true' then
    local healthType = redis.call('TYPE', KEYS[3]).ok
    if healthType ~= 'none' and healthType ~= 'hash' then
        return redis.error_reply('WRONGTYPE invalid webhook health')
    end
    redis.call('HSET', KEYS[3], 'failure_count', '0', 'last_failure_at', '',
               'last_success_at', ARGV[4], 'last_status', '200', 'last_error', '', 'disabled', '0')
    redis.call('EXPIRE', KEYS[3], ARGV[5])
end
if ARGV[2] == 'true' then
    redis.call('SET', KEYS[1], ARGV[3])
end
redis.call('SET', KEYS[2], ARGV[1])
return 1
`

func (s *SliceBStore) writeWebhook(ctx context.Context, c apix.Call, kind usercontent.WebhookType, enabled bool, setting *string) error {
	owner := c.Tenant()
	urlKey, toggleKey, healthKey := webhookURLKey(owner, kind), webhookToggleKey(owner, kind), webhookHealthKey(owner, kind)
	touched := []string{toggleKey}
	if enabled {
		touched = append(touched, healthKey)
	}
	var raw string
	if setting != nil {
		raw = *setting
		touched = append(touched, urlKey)
	}
	if err := c.Err(); err != nil {
		return err
	}
	_, err := s.store.cache.Do(ctx, "EVAL", writeWebhookConfig, "3", urlKey, toggleKey, healthKey,
		strconv.FormatBool(enabled), strconv.FormatBool(setting != nil), raw, strconv.FormatInt(s.store.clock.Now().Unix(), 10), healthTTLSeconds)
	if redisErr, ok := errors.AsType[*redisx.CallError](err); ok && redisErr.Kind == redisx.KindRejected {
		return err
	}
	// A lost Redis reply may still mean the write committed.
	return s.recheckWebhookWrites(ctx, owner, touched, err)
}

func (s *SliceBStore) recheckWebhookWrites(ctx context.Context, owner string, keys []string, writeErr error) error {
	if len(keys) == 0 {
		return writeErr
	}
	// Complete the fence and its cleanup even if the initiating request disconnects.
	// This capability checks only the already-authorized owner's deletion marker.
	maintenance, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	live := publicOwner{owner: owner, canceled: maintenance.Err}
	if err := s.store.docs.FencedRead(maintenance, live, owner, func(*docstore.Tx) error { return nil }); err != nil {
		// Keep the Redis cleanup bounded independently if the Firestore check used its budget.
		cleanup, stop := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer stop()
		if _, clearErr := s.store.cache.Del(cleanup, keys...); clearErr != nil {
			return errors.Join(usercontent.ErrUnavailable, clearErr, err)
		}
		return err
	}
	return writeErr
}

// WebhookStatus initializes five legacy toggles. The websocket-only setting has
// its own per-type routes but is absent from the status response.
func (s *SliceBStore) WebhookStatus(ctx context.Context, c apix.Call) (map[usercontent.WebhookType]bool, error) {
	if err := s.webhookAdmission(ctx, c); err != nil {
		return nil, err
	}
	owner := c.Tenant()
	types := [...]usercontent.WebhookType{usercontent.AudioBytes, usercontent.MemoryCreated, usercontent.RealtimeTranscript, usercontent.DaySummary, usercontent.ButtonEventWebhook}
	states := make(map[usercontent.WebhookType]bool, len(types))
	var touched []string
	var err error
	for _, kind := range types {
		key := webhookToggleKey(owner, kind)
		var state string
		var written bool
		state, written, err = s.webhookStatus(ctx, c, kind, key)
		if written {
			touched = append(touched, key)
		}
		if err != nil {
			break
		}
		states[kind] = state == "true"
	}
	return states, s.recheckWebhookWrites(ctx, owner, touched, err)
}

const initWebhookToggle = `
if redis.call('SET', KEYS[1], ARGV[1], 'NX') then
    return {ARGV[1], 1}
end
return {redis.call('GET', KEYS[1]), 0}
`

func (s *SliceBStore) webhookStatus(ctx context.Context, c apix.Call, kind usercontent.WebhookType, key string) (string, bool, error) {
	state, exists, err := s.store.cache.Get(ctx, key)
	if exists || err != nil {
		return state, false, err
	}
	raw, _, err := s.store.cache.Get(ctx, webhookURLKey(c.Tenant(), kind))
	if err != nil {
		return "", false, err
	}
	if callErr := c.Err(); callErr != nil {
		return "", false, callErr
	}
	initialized, err := s.store.cache.Do(ctx, "EVAL", initWebhookToggle, "1", key, strconv.FormatBool(configuredTarget(kind, raw) != ""))
	if err != nil {
		rejection, ok := errors.AsType[*redisx.CallError](err)
		return "", !ok || rejection.Kind == redisx.KindTransient, err
	}
	if len(initialized.Items) != 2 {
		return "", true, usercontent.ErrUnavailable
	}
	return initialized.Items[0].Str, initialized.Items[1].Int == 1, nil
}
