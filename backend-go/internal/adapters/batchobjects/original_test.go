package batchobjects

import (
	"bytes"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestOriginalGeneration(t *testing.T) {
	wal := []byte("WAL1 fixture original bytes")
	var mu sync.Mutex
	var encrypted []byte
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		q := r.URL.Query()
		switch r.Method {
		case http.MethodPost:
			if q.Get("ifGenerationMatch") != "0" {
				t.Error("mutable staging")
			}
			if encrypted != nil {
				http.Error(w, "exists", http.StatusPreconditionFailed)
				return
			}
			_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
			if err != nil {
				t.Error(err)
				return
			}
			parts := multipart.NewReader(r.Body, params["boundary"])
			if _, err = parts.NextPart(); err != nil {
				t.Error(err)
				return
			}
			data, err := parts.NextPart()
			if err != nil {
				t.Error(err)
				return
			}
			encrypted, err = io.ReadAll(data)
			if err != nil || len(encrypted) == 0 || bytes.Contains(encrypted, wal) {
				t.Error("expected encrypted object")
			}
		case http.MethodGet:
			if q.Get("alt") == "media" {
				if q.Get("generation") != "42" {
					t.Error("unpinned read")
				}
				if _, err := w.Write(encrypted); err != nil {
					t.Error(err)
				}
				return
			}
		default:
			t.Errorf("unexpected %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		if _, err := io.WriteString(w, `{"generation":"42"}`); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
	a := queuetest.Admitting(t, "owner")
	key := session.OriginalKey("content", 1)
	for _, fresh := range []bool{true, false} {
		ref, created, stageErr := store.StageCreated(t.Context(), a, key, wal)
		if stageErr != nil || created != fresh || ref.Generation != 42 {
			t.Fatalf("stage: %+v %v %v", ref, created, stageErr)
		}
		got, openErr := store.Open(t.Context(), a, key, ref)
		if openErr != nil || !bytes.Equal(got, wal) {
			t.Fatal("original was not recovered", openErr)
		}
	}
}
