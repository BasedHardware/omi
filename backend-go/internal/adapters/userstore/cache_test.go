package userstore_test

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestGeolocationCacheWritesAndDeduplicates(t *testing.T) {
	t.Parallel()
	cache := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-location-")
	call := apitest.CallForTest(t, uid)
	store := userstore.New(nil, cache, "", nil)
	lat, lon, address := 1.0002, 2.0, "Sample"
	location := users.Geolocation{Latitude: &lat, Longitude: &lon, Address: &address}
	if unchanged, err := store.CacheGeolocation(t.Context(), call, location); err != nil || unchanged {
		t.Fatalf("first location update: unchanged=%t err=%v", unchanged, err)
	}
	key := "users:" + uid + ":geolocation"
	if set, err := cache.Expire(t.Context(), key, time.Minute); err != nil || !set {
		t.Fatalf("shorten expiry: set=%t err=%v", set, err)
	}
	address = "Ignored change"
	if unchanged, err := store.CacheGeolocation(t.Context(), call, location); err != nil || !unchanged {
		t.Fatalf("duplicate location update: unchanged=%t err=%v", unchanged, err)
	}
	if ttl, _, _, err := cache.TTL(t.Context(), key); err != nil || ttl < 29*time.Minute || ttl > 30*time.Minute {
		t.Fatalf("renewed expiry: ttl=%v err=%v", ttl, err)
	}
	raw, ok, err := cache.Get(t.Context(), key)
	if err != nil || !ok {
		t.Fatalf("read location: present=%t err=%v", ok, err)
	}
	var stored users.Geolocation
	if err := json.Unmarshal([]byte(raw), &stored); err != nil || stored.Address == nil || *stored.Address != "Sample" {
		t.Fatalf("unexpected cached location: %s (%v)", raw, err)
	}
	lat = 1.00025 // Python round(..., 4) is 1.0003.
	if unchanged, err := store.CacheGeolocation(t.Context(), call, location); err != nil || unchanged {
		t.Fatalf("changed location at rounding boundary: unchanged=%t err=%v", unchanged, err)
	}
}
