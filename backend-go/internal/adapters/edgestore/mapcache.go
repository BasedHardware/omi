// Package edgestore implements the edge unit's ports: the rendered-map cache and its lock
// over Redis, the map provider with its pins, the flag store snapshot, trends, and the
// metrics exposition. Keys and field names are Python's, so both runtimes share them.
package edgestore

import (
	"context"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	// mapCacheTTL is how long a rendered map is shared (utils/static_map.py:47).
	mapCacheTTL = 7 * 24 * time.Hour
	// renderLockTTL bounds how long a crashed holder can make others wait
	// (utils/static_map.py:51).
	renderLockTTL = 30 * time.Second
	renderLock    = ":render-lock"
)

// MapCache is the shared cache of rendered maps and its stampede lock, in Redis under
// Python's keys: staticmap:<sha256> and staticmap:<sha256>:render-lock. It is a cache, so
// no failure here fails a request: each is logged with a closed cause and dropped.
type MapCache struct {
	redis *redisx.Client
	log   *slog.Logger
}

// NewMapCache returns the cache over r.
func NewMapCache(r *redisx.Client, log *slog.Logger) *MapCache {
	return &MapCache{redis: r, log: log}
}

func (c *MapCache) dropped(ctx context.Context, op string) {
	c.log.WarnContext(ctx, "static map cache call failed", slog.String("op", op))
}

// Get returns a cached render. A failed read and an empty value are a miss.
func (c *MapCache) Get(ctx context.Context, call apix.Call, key string) ([]byte, bool) {
	if call.Err() != nil {
		return nil, false
	}
	value, found, err := c.redis.Get(ctx, key)
	if err != nil {
		c.dropped(ctx, "read")
		return nil, false
	}
	if !found || value == "" {
		return nil, false
	}
	return []byte(value), true
}

// Put caches a render for seven days.
func (c *MapCache) Put(ctx context.Context, call apix.Call, key string, image []byte) {
	if call.Err() != nil {
		return
	}
	if err := c.redis.SetEX(ctx, key, string(image), mapCacheTTL); err != nil {
		c.dropped(ctx, "write")
	}
}

// Lock asks for the render lock of one map. A lock store that cannot be asked is reported,
// not hidden as "held": the caller then renders at once and does not wait.
func (c *MapCache) Lock(ctx context.Context, call apix.Call, key string) edge.LockState {
	if call.Err() != nil {
		return edge.LockUnavailable
	}
	acquired, err := c.redis.SetNX(ctx, key+renderLock, "1", renderLockTTL)
	switch {
	case err != nil:
		c.dropped(ctx, "lock")
		return edge.LockUnavailable
	case acquired:
		return edge.LockAcquired
	}
	return edge.LockHeld
}

// Unlock releases the render lock. The lock has a time to live, so a failed release only
// risks one duplicate render after this holder is done. It runs even when the request has
// ended: leaving the lock would make the next requests wait for nothing.
func (c *MapCache) Unlock(ctx context.Context, _ apix.Call, key string) {
	if _, err := c.redis.Del(context.WithoutCancel(ctx), key+renderLock); err != nil {
		c.dropped(ctx, "unlock")
	}
}
