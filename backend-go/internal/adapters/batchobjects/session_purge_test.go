package batchobjects

import (
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
)

func TestStagingRemovesOnlyExactVersionInChunkPrefix(t *testing.T) {
	key := strings.Repeat("a", 64)
	prefix := fmt.Sprintf("batch-pipeline/batch_pipeline_dev/session-staging/owners/%x/%s/", sha256.Sum256([]byte("owner")), key)
	var deleted atomic.Bool
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodGet:
			if r.URL.Query().Get("prefix") != prefix || r.URL.Query().Get("versions") != "true" {
				t.Errorf("wrong listing scope: %s", r.URL.RawQuery)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			w.Header().Set("Content-Type", "application/json")
			body := `{}`
			if !deleted.Load() {
				body = fmt.Sprintf(`{"items":[{"name":%q,"generation":"42"}]}`, prefix+"audio")
			}
			if _, err := w.Write([]byte(body)); err != nil {
				t.Error(err)
			}
		case http.MethodDelete:
			if !strings.HasSuffix(r.URL.Path, "/o/"+prefix+"audio") ||
				r.URL.Query().Get("generation") != "42" || r.URL.Query().Get("ifGenerationMatch") != "42" {
				t.Errorf("wrong deletion scope: %s", r.URL)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			deleted.Store(true)
			w.WriteHeader(http.StatusNoContent)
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
	if gone, err := staging.RemoveStaged(t.Context(), "owner", key, func() bool { return true }); gone || err != nil || deleted.Load() {
		t.Fatalf("deleted after the time was up: gone=%t %v", gone, err)
	}
	if gone, err := staging.RemoveStaged(t.Context(), "owner", key, func() bool { return false }); !gone || err != nil || !deleted.Load() {
		t.Fatalf("object was not deleted: gone=%t %v", gone, err)
	}
}
