package appsstore

import (
	"context"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// RemoveApp confirms ownership against the document in the committing snapshot.
func (s *Store) RemoveApp(ctx context.Context, c apix.Call, id string) error {
	uid, err := tenant(c)
	if err != nil {
		return err
	}
	ref, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var app struct {
			UID string `firestore:"uid"`
		}
		found, readErr := tx.Get(ref, &app)
		if readErr != nil {
			return readErr
		}
		if found && app.UID != uid {
			return docstore.ErrOwnerMismatch
		}
		return tx.Delete(ref)
	})
}

const approvedCacheName = "get_public_approved_apps_data:v2"

// InvalidateApp evicts both catalog encodings, then the popular list and app projection.
func (s *Store) InvalidateApp(ctx context.Context, c apix.Call, id string, approved, popular bool) error {
	if _, err := tenant(c); err != nil {
		return err
	}
	if approved {
		if err := s.invalidate(ctx, s.public, []string{approvedCacheName, approvedCacheName + ":reviews=0", approvedCacheName + ":reviews=1"}, publicCacheKey, cacheKey(approvedCacheName)); err != nil {
			return err
		}
	}
	if popular {
		if err := s.invalidate(ctx, s.popular, []string{popularCacheName}, cacheKey(popularCacheName)); err != nil {
			return err
		}
	}
	if _, err := s.redis.Del(ctx, "apps:projection:v2:"+id); err != nil {
		return cacheDown(err)
	}
	return nil
}

func (s *Store) invalidate(ctx context.Context, sl *slot, names []string, keys ...string) error {
	select {
	case sl.gate <- struct{}{}:
	case <-ctx.Done():
		return ctx.Err()
	}
	sl.installs = nil
	_, err := s.redis.Del(ctx, keys...)
	<-sl.gate
	if err != nil {
		return cacheDown(err)
	}
	event, err := json.Marshal(map[string]any{"event": "invalidate", "keys": names, "timestamp": float64(s.clock.Now().UnixMicro()) / 1e6})
	if err != nil {
		return err
	}
	if _, err = s.redis.Do(ctx, "PUBLISH", invalidationChannel, string(event)); err != nil {
		s.cacheWriteFailures.Add(1)
	}
	return nil
}
