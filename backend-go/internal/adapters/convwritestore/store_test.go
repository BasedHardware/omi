package convwritestore

import (
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestMarkerRefresh(t *testing.T) {
	r := redistest.Open(t, os.Getenv)
	s := Store{Redis: r}
	key := redistest.Unique(t, capablePrefix)
	now := time.Unix(0, 0)
	ctx := t.Context()
	if !s.note(ctx, key, now, false) {
		t.Fatal("first write")
	}
	if _, err := r.Do(ctx, "EXPIRE", key, "60"); err != nil {
		t.Fatal(err)
	}
	for _, age := range []time.Duration{time.Minute, time.Hour} {
		if !s.note(ctx, key, now.Add(age), false) {
			t.Fatal("marker missing")
		}
		ttl, err := r.Do(ctx, "TTL", key)
		if err != nil || (ttl.Int > 60) != (age == time.Hour) {
			t.Fatalf("age %v: %d %v", age, ttl.Int, err)
		}
	}
	if _, err := r.Do(ctx, "DEL", key); err != nil {
		t.Fatal(err)
	}
}
