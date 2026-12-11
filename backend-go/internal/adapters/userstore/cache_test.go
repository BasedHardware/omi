package userstore_test

import (
	"encoding/json"
	"os"
	"testing"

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
	lat, lon, address := 1.0, 2.0, "Sample"
	location := users.Geolocation{Latitude: &lat, Longitude: &lon, Address: &address}
	if unchanged, err := store.CacheGeolocation(t.Context(), call, location); err != nil || unchanged {
		t.Fatalf("first location update: unchanged=%t err=%v", unchanged, err)
	}
	address = "Ignored change"
	if unchanged, err := store.CacheGeolocation(t.Context(), call, location); err != nil || !unchanged {
		t.Fatalf("duplicate location update: unchanged=%t err=%v", unchanged, err)
	}
	raw, ok, err := cache.Get(t.Context(), "users:"+uid+":geolocation")
	if err != nil || !ok {
		t.Fatalf("read location: present=%t err=%v", ok, err)
	}
	var stored users.Geolocation
	if err := json.Unmarshal([]byte(raw), &stored); err != nil || stored.Address == nil || *stored.Address != "Sample" {
		t.Fatalf("unexpected cached location: %s (%v)", raw, err)
	}
}
