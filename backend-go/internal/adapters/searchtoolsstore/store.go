// Package searchtoolsstore implements tenant storage and integration quotas.
package searchtoolsstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store provides tenant reads, task transactions and notification checks.
type Store struct {
	Docs *docstore.Store
	// GlobalGate reads only memory_control/global_read_gate.
	GlobalGate func(context.Context, apix.Call) (map[string]any, error)
	Redis      *redisx.Client
	Clock      clock.Clock
	// AfterTask delivers best-effort push and reminder reconciliation after commit.
	AfterTask func(context.Context, apix.Call, string, bool)
}

// Status reads the deletion marker for apix.
func (s Store) Status(ctx context.Context, uid string) (apix.Marker, error) {
	m, err := s.Docs.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: m != nil, Status: m["wipe_status"]}, err
}

// CheckTarget also fences admin sends whose principal has no tenant.
func (s Store) CheckTarget(ctx context.Context, c apix.Call, uid string) error {
	if err := c.Err(); err != nil {
		return err
	}
	if c.Tenant() != uid && c.Principal().Class != apix.AuthAdminKey {
		return docstore.ErrOwnerMismatch
	}
	m, err := s.Status(ctx, uid)
	if err != nil {
		return &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Account status unavailable"}
	}
	if docstore.Blocks(m.Exists, m.Status) {
		return &apix.Error{Status: 403, Reason: apix.ReasonAccountDeleting, Detail: "Account pending deletion"}
	}
	return nil
}

const reserve = `
local n=tonumber(redis.call('GET',KEYS[1]) or '0')
if n>=10 then return {0,0,redis.call('TTL',KEYS[1])} end
n=redis.call('INCR',KEYS[1])
if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end
return {1,10-n,redis.call('TTL',KEYS[1])}`

// Reserve checks installation and reserves a per-app, per-user hourly slot.
func (s Store) Reserve(ctx context.Context, c apix.Call, aid string) (map[string]string, error) {
	uid := c.Tenant()
	if err := s.CheckTarget(ctx, c, uid); err != nil {
		return nil, err
	}
	installed, err := s.Redis.Do(ctx, "SISMEMBER", "users:"+uid+":enabled_plugins", aid)
	if err != nil {
		return nil, err
	}
	if installed.Int != 1 {
		return nil, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "User does not have this app installed"}
	}
	now := s.Clock.Now().UTC()
	key := "rl:integration-notification:" + aid + ":" + uid + ":" + now.Format("2006-01-02-15")
	result, err := s.Redis.Do(ctx, "EVAL", reserve, "1", key, redisx.Itoa(3600-now.Unix()%3600))
	if err != nil {
		return nil, err
	}
	if len(result.Items) != 3 {
		return nil, errors.New("unexpected reservation response")
	}
	reset := redisx.Itoa(max(0, result.Items[2].Int))
	headers := map[string]string{"X-RateLimit-Limit": "10", "X-RateLimit-Remaining": redisx.Itoa(result.Items[1].Int), "X-RateLimit-Reset": reset}
	if result.Items[0].Int == 0 {
		headers["Retry-After"] = reset
		return nil, &apix.Error{Status: 429, Reason: apix.ReasonRateLimited, Header: headers, Detail: "Rate limit exceeded. Maximum 10 notifications per hour."}
	}
	return headers, nil
}
