package userstore

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ClearPreferredApp removes only the authenticated owner’s selection.
func (s *Store) ClearPreferredApp(ctx context.Context, call apix.Call) error {
	if s.redis == nil {
		return errors.New("preferred app cache unavailable")
	}
	_, err := s.redis.Del(ctx, "user:"+call.Tenant()+":preferred_app")
	return err
}

// CacheGeolocation stores a bounded location with the shared Redis expiry.
func (s *Store) CacheGeolocation(ctx context.Context, call apix.Call, value users.Geolocation) (bool, error) {
	if s.redis == nil {
		return false, errors.New("geolocation cache unavailable")
	}
	key := "users:" + call.Tenant() + ":geolocation"
	raw, ok, err := s.redis.Get(ctx, key)
	if err != nil {
		return false, err
	}
	var prior users.Geolocation
	if ok && json.Unmarshal([]byte(raw), &prior) == nil && prior.Latitude != nil && prior.Longitude != nil &&
		math.RoundToEven(*prior.Latitude*10000) == math.RoundToEven(*value.Latitude*10000) &&
		math.RoundToEven(*prior.Longitude*10000) == math.RoundToEven(*value.Longitude*10000) {
		return true, nil
	}
	encoded, err := json.Marshal(value)
	if err != nil {
		return false, err
	}
	if err := s.redis.SetEX(ctx, key, string(encoded), 30*time.Minute); err != nil && s.log != nil {
		s.log.WarnContext(ctx, "geolocation cache write failed")
	}
	return false, nil
}
