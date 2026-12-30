package batchobjects

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
)

func TestStagingRemovesOnlyExactVersionInChunkPrefix(t *testing.T) {
	key := strings.Repeat("a", 64)
	prefix := fmt.Sprintf("batch-pipeline/batch_pipeline_dev/session-staging/owners/%x/%s/", sha256.Sum256([]byte("owner")), key)
	audio := prefix + "audio"
	neighbor := strings.TrimSuffix(prefix, "/") + "-neighbor/audio"
	cold := heldPrefix(audio)
	siblingKey := strings.Repeat("b", 64)
	siblingPrefix := strings.Replace(prefix, key, siblingKey, 1)
	sibling := heldPrefix(siblingPrefix) + "audio"
	const concurrentlyRemoved = 41
	remaining := []*gcs.Object{
		{Name: audio, Generation: concurrentlyRemoved},
		{Name: audio, Generation: 42},
		{Name: audio, Generation: 43},
		{Name: neighbor, Generation: 44},
		{Name: cold, Generation: 45}, {Name: sibling, Generation: 46},
	}
	var mu sync.Mutex
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		query := r.URL.Query()
		switch r.Method {
		case http.MethodGet:
			scope := query.Get("prefix")
			valid := scope == prefix || scope == heldPrefix(prefix) || scope == siblingPrefix || scope == heldPrefix(siblingPrefix)
			if !valid || query.Get("versions") != "true" {
				t.Errorf("wrong listing scope: %s", r.URL.RawQuery)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			var page gcs.Objects
			for _, object := range remaining {
				if strings.HasPrefix(object.Name, query.Get("prefix")) {
					page.Items = append(page.Items, object)
				}
			}
			w.Header().Set("Content-Type", "application/json")
			if err := json.NewEncoder(w).Encode(page); err != nil {
				t.Error(err)
			}
		case http.MethodDelete:
			generation := query.Get("generation")
			target := audio
			if strings.HasSuffix(r.URL.Path, "/o/"+cold) {
				target = cold
			}
			if !strings.HasSuffix(r.URL.Path, "/o/"+target) || generation == "" || query.Get("ifGenerationMatch") != generation {
				t.Errorf("wrong deletion scope: %s", r.URL)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			for i, object := range remaining {
				if object.Name != target || generation != strconv.FormatInt(object.Generation, 10) {
					continue
				}
				remaining = append(remaining[:i], remaining[i+1:]...)
				if object.Generation == concurrentlyRemoved {
					// Another eraser removed this listed generation before our delete.
					w.WriteHeader(http.StatusNotFound)
				} else {
					w.WriteHeader(http.StatusNoContent)
				}
				return
			}
			t.Errorf("unexpected delete of generation %s", generation)
			w.WriteHeader(http.StatusBadRequest)
		default:
			w.WriteHeader(http.StatusMethodNotAllowed)
		}
	}))
	defer server.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	staging := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev"}
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	// The sibling has only a held copy. A read-only expiry check must still find it.
	if gone, err := staging.StagingExpired(ctx, "owner", siblingKey); gone || err != nil {
		t.Fatalf("held version: %t %v", gone, err)
	}
	if gone, err := staging.StagingExpired(ctx, "owner", key); gone || err != nil {
		t.Fatalf("live versions: %t %v", gone, err)
	}
	if gone, err := staging.RemoveStaged(ctx, "owner", key, func() bool { return true }); gone || err != nil {
		t.Fatalf("removal after the time was up: gone=%t %v", gone, err)
	}
	mu.Lock()
	untouched := len(remaining)
	mu.Unlock()
	if untouched != 6 {
		t.Fatalf("deleted after the time was up: %d versions left, want 6", untouched)
	}
	// Releasing a held copy must not make the staged source look expired.
	if gone, err := staging.RemoveHeld(ctx, "owner", key, func() bool { return false }); !gone || err != nil {
		t.Fatalf("held copy removal: %t %v", gone, err)
	}
	if gone, err := staging.StagingExpired(ctx, "owner", key); gone || err != nil {
		t.Fatalf("staged source after held copy removal: %t %v", gone, err)
	}
	mu.Lock()
	heldRemoved := len(remaining) == 5 && remaining[4].Name == sibling
	// A new held generation must also be removed by a full purge.
	remaining = append(remaining, &gcs.Object{Name: cold, Generation: 47})
	mu.Unlock()
	if !heldRemoved {
		t.Fatal("expected only the requested held copy to be removed")
	}
	if gone, err := staging.RemoveStaged(ctx, "owner", key, func() bool { return false }); !gone || err != nil {
		t.Fatalf("staged audio was not removed: gone=%t %v", gone, err)
	}
	if gone, err := staging.StagingExpired(ctx, "owner", key); !gone || err != nil {
		t.Fatalf("expired prefix: %t %v", gone, err)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(remaining) != 2 || remaining[1].Name != sibling || remaining[0].Name != neighbor || remaining[0].Generation != 44 {
		t.Fatalf("remaining versions = %v, want only the neighboring objects", remaining)
	}
}
