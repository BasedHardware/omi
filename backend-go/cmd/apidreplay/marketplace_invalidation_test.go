package apidreplay

import (
	"context"
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestCatalogEvictsOnPythonInvalidation(t *testing.T) {
	r := catalogRedis(t)
	b := docstoretest.Open(t)
	raw, err := os.ReadFile("../../parity/port_goldens/app-removal/app-removal-popular.json")
	if err != nil {
		t.Fatal(err)
	}
	var events struct {
		Then struct {
			Invalidations []struct {
				Channel string          `json:"channel"`
				Payload json.RawMessage `json:"payload"`
			} `json:"invalidations"`
		} `json:"then"`
	}
	if err = json.Unmarshal(raw, &events); err != nil || len(events.Then.Invalidations) != 2 {
		t.Fatal("expected two Python invalidations", err)
	}
	ctx, stop := context.WithTimeout(t.Context(), 30*time.Second)
	defer stop()
	store := appsstore.New(b.Store, r, clock.Fixed{T: time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)})
	done := make(chan struct{})
	go func() { defer close(done); store.WatchInvalidations(ctx) }()
	defer func() { stop(); <-done }()
	call := apitest.CallForTest(t, "")
	if _, err = store.Public(ctx, call, false); err != nil {
		t.Fatal(err)
	}
	if _, err = store.Popular(ctx, call); err != nil {
		t.Fatal(err)
	}
	catalogCache(t, r)
	doc := b.Raw.Doc("plugins_data/alpha")
	_, err = doc.Set(ctx, map[string]any{"id": "alpha", "uid": "uid-test-maker", "name": "Alpha", "category": "other", "author": "Test", "description": "A note", "image": "img", "capabilities": []string{"chat"}, "private": false, "approved": true, "is_popular": true})
	if err != nil {
		t.Fatal(err)
	}
	const popular = "cache:Z2V0X3BvcHVsYXJfYXBwc19kYXRhOnYy"
	if _, err = r.Del(ctx, popular); err != nil {
		t.Fatal(err)
	}
	for _, event := range events.Then.Invalidations {
		for {
			count, err := r.Do(ctx, "PUBLISH", event.Channel, string(event.Payload))
			if err != nil {
				t.Fatal(err)
			}
			if count.Int > 0 {
				break
			}
			time.Sleep(10 * time.Millisecond)
		}
	}
	for {
		public, err := store.Public(ctx, call, false)
		if err != nil {
			t.Fatal(err)
		}
		top, err := store.Popular(ctx, call)
		if err != nil {
			t.Fatal(err)
		}
		if len(public.Apps) == 1 && len(top.Apps) == 1 {
			break
		}
		select {
		case <-ctx.Done():
			t.Fatal("catalog still stale")
		case <-time.After(10 * time.Millisecond):
		}
	}
	catalogCache(t, r)
}
