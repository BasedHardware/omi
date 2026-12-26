package usernotificationstore

import (
	"context"
	"log/slog"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// Activity records the two independently throttled authentication effects.
type Activity struct {
	store *Store
	redis *redisx.Client
	clock clock.Clock
	log   *slog.Logger
}

// NewActivity constructs the platform and device activity writer.
func NewActivity(store *Store, redis *redisx.Client, clock clock.Clock, log *slog.Logger) *Activity {
	return &Activity{store: store, redis: redis, clock: clock, log: log}
}

// RecordClientActivity keeps this telemetry best-effort while fencing both writes.
func (a *Activity) RecordClientActivity(ctx context.Context, call apix.Call, client usernotifications.ClientActivity) {
	a.Record(ctx, call, client)
}

// Record is RecordClientActivity for a caller holding the request's liveness but no
// apix.Call: apid's admission ActivityHook.
func (a *Activity) Record(ctx context.Context, live docstore.Live, client usernotifications.ClientActivity) {
	prefix := "users:" + live.Tenant() + ":"
	if client.Platform != "" {
		a.once(ctx, prefix+"platform_write:"+client.Platform, writeacct.ActivityUser, func() error {
			return a.writePlatform(ctx, live, client)
		})
	}
	if client.DeviceID != "" {
		a.once(ctx, prefix+"client_device_write:"+client.DeviceID, writeacct.ActivityDevice, func() error {
			return a.writeDevice(ctx, live, client)
		})
	}
}

// once writes if this request takes the throttle key, and counts the outcome either way.
func (a *Activity) once(ctx context.Context, key string, effect writeacct.Effect, write func() error) {
	if !a.acquire(ctx, key) {
		writeacct.Record(ctx, effect, writeacct.SkippedThrottle)
		return
	}
	err := write()
	writeacct.Record(ctx, effect, writeacct.Result(err))
	if err != nil {
		a.log.WarnContext(ctx, "notification client activity write failed", "effect", string(effect))
	}
}

func (a *Activity) acquire(ctx context.Context, key string) bool {
	if a.redis == nil {
		return true
	}
	acquired, err := a.redis.SetNX(ctx, key, "1", 10*time.Minute)
	return err != nil || acquired
}

func (a *Activity) writePlatform(ctx context.Context, live docstore.Live, client usernotifications.ClientActivity) error {
	now := a.clock.Now().UTC()
	return a.store.write(ctx, live, func(tx *docstore.Tx, ref docstore.Ref) error {
		var user map[string]any
		exists, err := tx.Get(ref, &user)
		if err != nil {
			return err
		}
		var used []any
		if platforms, ok := user["platforms_used"].([]any); ok {
			used = platforms
		}
		if !slices.Contains(used, any(client.Platform)) {
			used = append(used, client.Platform)
		}
		fields := map[string]any{
			"last_active_at": now, "last_active_at_" + client.Platform: now,
			"last_active_platform": client.Platform, "last_active_os": client.OS, "platforms_used": used,
		}
		if !pyvalue.Truthy(user["signup_platform"]) {
			fields["signup_platform"], fields["signup_os"] = client.Platform, client.OS
			fields["signup_platform_at"] = now
			if created := user["created_at"]; pyvalue.Truthy(created) {
				fields["signup_platform_at"] = created
			}
		}
		if exists {
			return tx.Update(ref, fields)
		}
		return tx.Merge(ref, fields)
	})
}

func (a *Activity) writeDevice(ctx context.Context, live docstore.Live, client usernotifications.ClientActivity) error {
	ref, err := docstore.Doc("users", live.Tenant(), "client_devices", client.DeviceID)
	if err != nil {
		return err
	}
	now := a.clock.Now().UTC()
	return a.store.docs.Fenced(ctx, live, live.Tenant(), func(tx *docstore.Tx) error {
		var device map[string]any
		exists, err := tx.Get(ref, &device)
		if err != nil {
			return err
		}
		fields := map[string]any{"platform": client.OS, "device_class": nil, "last_seen_at": now}
		if client.Platform != "" {
			fields["device_class"] = client.Platform
		}
		if client.Version != "" {
			fields["app_version"] = client.Version
		}
		if !exists {
			fields["first_seen_at"] = now
		}
		return tx.Merge(ref, fields)
	})
}
