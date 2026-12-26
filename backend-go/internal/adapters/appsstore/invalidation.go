package appsstore

import (
	"context"
	"encoding/json"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const invalidationChannel = "cache_invalidation"

// WatchInvalidations follows the process-cache events sent by marketplace writers.
func (s *Store) WatchInvalidations(ctx context.Context) {
	for ctx.Err() == nil {
		if sub, err := s.redis.Subscribe(ctx, invalidationChannel); err == nil {
			s.receiveInvalidations(ctx, sub)
			sub.Close()
		}
		select {
		case <-ctx.Done():
			return
		case <-s.clock.After(time.Second):
		}
	}
}

func (s *Store) receiveInvalidations(ctx context.Context, sub *redisx.Subscription) {
	for {
		select {
		case <-ctx.Done():
			return
		case <-sub.Done():
			return
		case msg := <-sub.Messages():
			var event struct {
				Event string   `json:"event"`
				Keys  []string `json:"keys"`
			}
			if json.Unmarshal([]byte(msg.Payload), &event) != nil || event.Event != "invalidate" {
				continue
			}
			if slices.Contains(event.Keys, approvedCacheName) {
				// Older publishers only evict the legacy entry. Remove both before allowing a refill.
				if _, err := s.redis.Del(ctx, publicCacheKey, cacheKey(approvedCacheName)); err != nil {
					s.cacheWriteFailures.Add(1)
				}
				s.public.expire(ctx)
			}
			if slices.Contains(event.Keys, popularCacheName) {
				s.popular.expire(ctx)
			}
		}
	}
}

func (sl *slot) expire(ctx context.Context) {
	select {
	case sl.gate <- struct{}{}:
		sl.installs = nil
		<-sl.gate
	case <-ctx.Done():
	}
}
