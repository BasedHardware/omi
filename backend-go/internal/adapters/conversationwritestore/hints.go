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
	if call.Err() != nil {
		return
	}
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
	ctx, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
	defer cancel()
	_, err := h.Redis.Do(ctx, "EVAL", update, "2", "memories-visibility:"+id, "public-memories", call.Tenant(), id, value)
	h.report(ctx, err)
}

// PeopleStats advances the cache generation used by readers.
func (h Hints) PeopleStats(ctx context.Context, call apix.Call) {
	if call.Err() != nil {
		return
	}
	id, err := uuid.NewRandom()
	if err != nil {
		h.report(ctx, err)
		return
	}
	ctx, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
	defer cancel()
	h.report(ctx, h.Redis.SetEX(ctx, "people_stats:v1:"+call.Tenant()+":generation",
		hex.EncodeToString(id[:]), 24*time.Hour))
}

func (h Hints) report(ctx context.Context, err error) {
	if err != nil && h.Log != nil {
		h.Log.WarnContext(ctx, "conversation write cache hint failed")
	}
}
