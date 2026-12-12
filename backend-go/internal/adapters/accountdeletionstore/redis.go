package accountdeletionstore

import (
	"context"
	"strconv"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Mirror is mandatory even when Firestore has no plugin document.
type Mirror interface {
	Acquire(context.Context, string, string) error
	Renew(context.Context, string, string) error
	Release(context.Context, string, string) error
	Clear(context.Context, string, string) error
	Plugins(context.Context, string) (map[string]any, error)
}

// Redis implements the Python run lock and plugin mirror.
type Redis struct{ Client *redisx.Client }

func lock(uid string) string { return "sync_job_lock:account-deletion:" + uid }

// Acquire excludes other workers.
func (r Redis) Acquire(ctx context.Context, uid, token string) error {
	ok, err := r.Client.SetNX(ctx, lock(uid), token, lease)
	if err == nil && !ok {
		return api.ErrBusy
	}
	return err
}

// Renew only extends the current holder.
func (r Redis) Renew(ctx context.Context, uid, token string) error {
	v, err := r.Client.Do(ctx, "EVAL", "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('expire',KEYS[1],ARGV[2]) end return 0", "1", lock(uid), token, strconv.Itoa(int(lease.Seconds())))
	if err == nil && v.Int != 1 {
		return api.ErrBusy
	}
	return err
}

// Release never deletes a successor's lock.
func (r Redis) Release(ctx context.Context, uid, token string) error {
	_, err := r.Client.Do(ctx, "EVAL", "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end return 0", "1", lock(uid), token)
	return err
}

func scalars() []string {
	return []string{"notion_crm_api_key", "notion_database_id", "zapier_user_status", "zapier_connection_id", "multion_user_id"}
}

// Clear removes all seven keys before Firestore to prevent re-adoption.
func (r Redis) Clear(ctx context.Context, uid, token string) error {
	args := []string{"EVAL", "if redis.call('get',KEYS[1])~=ARGV[1] then return 0 end redis.call('del',unpack(KEYS,2)) return 1", "8", lock(uid)}
	for _, k := range append(scalars(), "zapier_subscribes", "plugin_credential_rev") {
		args = append(args, k+":"+uid)
	}
	v, err := r.Client.Do(ctx, append(args, token)...)
	if err == nil && v.Int != 1 {
		return api.ErrBusy
	}
	return err
}

// Plugins supplies pre-backfill gaps only. Omit hook values.
func (r Redis) Plugins(ctx context.Context, uid string) (map[string]any, error) {
	out := map[string]any{}
	for _, k := range scalars() {
		v, ok, err := r.Client.Get(ctx, k+":"+uid)
		if err != nil {
			return nil, err
		}
		if ok {
			out[k] = v
		}
	}
	hooks, err := r.Client.SMembers(ctx, "zapier_subscribes:"+uid)
	if err != nil {
		return nil, err
	}
	out["zapier_subscribes"] = hooks
	return out, nil
}
