package main

import (
	"log/slog"
	"maps"
	"os"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type liveFixture string

func (l liveFixture) Tenant() string { return string(l) }
func (l liveFixture) Err() error     { return nil }

func TestMarkerMeterSeparatesGateAndFence(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" {
		t.Skip("requires Firestore emulator")
	}
	// An implicit SDK emulator connection bypasses the accounting interceptors.
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	ctx := t.Context()
	m := new(meter)
	store, err := docstore.Open(ctx, docstore.Config{Project: "demo-parity-marker-meter", Emulator: host}, m.accounting())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := store.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	const owner liveFixture = "meter-owner"
	if _, markerErr := store.ReadDeletionMarker(ctx, owner.Tenant()); markerErr != nil {
		t.Fatal(markerErr)
	}
	ref, err := docstore.Doc(docstore.MarkerCollection, owner.Tenant())
	if err != nil {
		t.Fatal(err)
	}
	if err := store.FencedRead(ctx, owner, owner.Tenant(), func(tx *docstore.Tx) error {
		var fields map[string]any
		_, err := tx.Get(ref, &fields)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if reads, gate, fence := m.reads.Load(), m.gateReads.Load(), m.fenceReads.Load(); reads != 3 || gate != 1 || fence != 1 {
		t.Fatalf("reads=%d gate=%d fence=%d, want 3, 1, 1", reads, gate, fence)
	}
}

func TestRedisSetSeedsSurviveOutage(t *testing.T) {
	addr := os.Getenv("REDIS_TEST_ADDR")
	if addr == "" {
		t.Skip("requires private Redis")
	}
	ctx := t.Context()
	w := &wiring{kit: &Kit{}}
	t.Cleanup(func() { w.close(slog.Default()) })
	req := resetRequest{
		Redis:     map[string]string{"plain": "value"},
		RedisSets: map[string][]string{"enabled": {"app", "app"}, "empty": {}},
		RedisDown: true,
	}
	if err := w.seedRedis(ctx, config{redisAddr: addr, redisPass: os.Getenv("REDIS_TEST_PASSWORD")}, req); err != nil {
		t.Fatal(err)
	}
	if _, err := w.kit.Redis.SMembers(ctx, "enabled"); err == nil {
		t.Fatal("handler Redis unexpectedly available")
	}
	if got, err := w.redis.SMembers(ctx, "enabled"); err != nil || !slices.Equal(got, []string{"app"}) {
		t.Fatalf("seeded set=%v error=%v", got, err)
	}
	if got, err := w.observeRedis(ctx, []string{"plain", "empty"}); err != nil || !maps.Equal(got, map[string]any{"plain": "value", "empty": nil}) {
		t.Fatalf("observed Redis=%v error=%v", got, err)
	}
}
