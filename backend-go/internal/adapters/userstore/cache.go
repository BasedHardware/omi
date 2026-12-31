package userstore

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// ClearPreferredApp removes only the authenticated owner’s selection.
func (s *Store) ClearPreferredApp(ctx context.Context, call apix.Call) error {
	if s.redis == nil {
		return errors.New("preferred app cache unavailable")
	}
	_, err := s.redis.Del(ctx, "user:"+call.Tenant()+":preferred_app")
	return err
}

const geolocationTTL = 30 * time.Minute

// CacheGeolocation stores a bounded location with the shared Redis expiry.
func (s *Store) CacheGeolocation(ctx context.Context, call apix.Call, value users.Geolocation) (unchanged bool, err error) {
	outcome := writeacct.Error
	defer func() { writeacct.Record(ctx, writeacct.Geolocation, outcome) }()
	if s.redis == nil {
		return false, errors.New("geolocation cache unavailable")
	}
	key := "users:" + call.Tenant() + ":geolocation"
	raw, ok, err := s.redis.Get(ctx, key)
	if err != nil {
		return false, err
	}
	// Only the coordinates are compared; captured_at is stored as Python's str(datetime).
	var prior struct {
		Latitude  *float64 `json:"latitude"`
		Longitude *float64 `json:"longitude"`
	}
	if ok && json.Unmarshal([]byte(raw), &prior) == nil && prior.Latitude != nil && prior.Longitude != nil &&
		math.RoundToEven(*prior.Latitude*10000) == math.RoundToEven(*value.Latitude*10000) &&
		math.RoundToEven(*prior.Longitude*10000) == math.RoundToEven(*value.Longitude*10000) {
		if renewed, err := s.redis.Expire(ctx, key, geolocationTTL); err == nil && renewed {
			outcome = writeacct.SkippedUnchanged
		} else if s.log != nil {
			s.log.WarnContext(ctx, "geolocation cache renewal failed")
		}
		return true, nil
	}
	// Python swallows a failed cache write; the request still answers 200.
	if err := s.redis.SetEX(ctx, key, geolocationJSON(value), geolocationTTL); err != nil {
		if s.log != nil {
			s.log.WarnContext(ctx, "geolocation cache write failed")
		}
		return false, nil
	}
	outcome = writeacct.Committed
	return false, nil
}
