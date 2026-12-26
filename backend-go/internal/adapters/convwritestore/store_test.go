package convwritestore

import (
	"context"
	"os"
	"strconv"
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

func TestBetaMarkerRefresh(t *testing.T) {
	r := redistest.Open(t, os.Getenv)
	s := Store{Redis: r}
	key := redistest.Unique(t, betaPrefix)
	now := time.Unix(0, 0)
	ctx := t.Context()
	canceled, cancel := context.WithCancel(ctx)
	cancel()
	if s.note(canceled, key, now, true) || len(s.betaRefresh) != 0 {
		t.Fatal("failed beta write retained its refresh claim")
	}
	if _, err := r.Do(ctx, "SET", key, "1", "EX", strconv.Itoa(markerTTL-600)); err != nil {
		t.Fatal(err)
	}
	if !s.note(ctx, key, now, true) {
		t.Fatal("retry")
	}
	if ttl, err := r.Do(ctx, "TTL", key); err != nil || ttl.Int > markerTTL-600 || ttl.Int <= markerTTL-3600 {
		t.Fatalf("unexpected TTL on a recent shared marker: %d %v", ttl.Int, err)
	}
	if _, err := r.Do(ctx, "DEL", key); err != nil {
		t.Fatal(err)
	}
}

func TestMarkerEviction(t *testing.T) {
	now := time.Unix(12345, 0)
	claims := make(map[string]time.Time, markerLimit)
	for i := range markerLimit {
		claims[strconv.Itoa(i)] = now.Add(-time.Hour)
	}
	claims["0"] = now
	rememberMarker(&claims, "new", now, true)
	if len(claims) != 2 || claims["0"] != now || claims["new"] != now {
		t.Fatal("expected only expired beta claims to be evicted")
	}
	for i := range markerLimit {
		rememberMarker(&claims, strconv.Itoa(i), now, false)
	}
	if len(claims) != 1 || claims[strconv.Itoa(markerLimit-1)] != now {
		t.Fatal("expected only the latest capable client after overflow")
	}
}
