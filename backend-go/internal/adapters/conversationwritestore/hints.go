package conversationwritestore

import (
	"context"
	"encoding/hex"
	"log/slog"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Hints updates the Python-compatible Redis keys after Firestore commits.
type Hints struct {
	Redis *redisx.Client
	Log   *slog.Logger
}

// Visibility refreshes the shared link lookup and public membership.
func (h Hints) Visibility(ctx context.Context, call apix.Call, id, value string) {
	// A delayed unpublish must not evict a different tenant's mapping.
	const update = `
 if ARGV[3] == 'private' then
   local owner = redis.call('GET', KEYS[1])
   if owner and owner ~= ARGV[1] then return 0 end
   redis.call('DEL', KEYS[1])
   return redis.call('SREM', KEYS[2], ARGV[2])
 end
 redis.call('SET', KEYS[1], ARGV[1], 'EX', 86400)
 return redis.call('SADD', KEYS[2], ARGV[2])`
	h.write(ctx, call, func(bounded context.Context, uid string) error {
		_, err := h.Redis.Do(bounded, "EVAL", update, "2", "memories-visibility:"+id, "public-memories", uid, id, value)
		return err
	})
}

// PeopleStats advances the cache generation used by readers.
func (h Hints) PeopleStats(ctx context.Context, call apix.Call) {
	h.write(ctx, call, func(bounded context.Context, uid string) error {
		id, err := uuid.NewRandom()
		if err != nil {
			return err
		}
		return h.Redis.SetEX(bounded, "people_stats:v1:"+uid+":generation", hex.EncodeToString(id[:]), 24*time.Hour)
	})
}

// Both hints are best effort after the durable write. Keep the same deadline,
// cancellation check and redacted warning for every failure path.
func (h Hints) write(ctx context.Context, call apix.Call, fn func(context.Context, string) error) {
	if call.Err() != nil {
		return
	}
	bounded, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
	defer cancel()
	if err := fn(bounded, call.Tenant()); err != nil && h.Log != nil {
		h.Log.WarnContext(ctx, "conversation write cache hint failed")
	}
}
