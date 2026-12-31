package batchobjects

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestCopyHeldPinsOnlyTheChunk(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	key := session.Key("owner", 1, sha256.Sum256([]byte("piece")))
	objects := SessionObjects{Bucket: "fixture", Namespace: "batch_pipeline_dev"}
	src := objects.audioName(a, key)
	dst := heldPrefix(src)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		result := gcs.Object{Size: 123, Crc32c: "AAAAAA==", Name: src, Generation: 7}
		switch r.Method {
		case http.MethodGet:
			if !strings.HasSuffix(r.URL.Path, "/o/"+src) || q.Get("generation") != "7" {
				t.Error("unbound source read")
			}
		case http.MethodPost:
			var copySpec gcs.Object
			if !strings.Contains(r.URL.Path, "/o/"+src+"/copyTo/") || !strings.HasSuffix(r.URL.Path, "/o/"+dst) ||
				q.Get("ifGenerationMatch") != "0" || q.Get("sourceGeneration") != "7" || q.Get("ifSourceGenerationMatch") != "7" ||
				json.NewDecoder(r.Body).Decode(&copySpec) != nil || copySpec.StorageClass != "COLDLINE" {
				t.Error("unbound copy")
			}
			result.Name, result.Generation, result.StorageClass = dst, 9, "COLDLINE"
		default:
			t.Error("unexpected storage operation")
		}
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(result); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	objects.Objects = client.Objects
	ref := session.ObjectRef{URI: "gs://fixture/" + src, Generation: 7}
	if _, err = objects.CopyHeld(t.Context(), a, session.OriginalKey("upload", 1), ref); !errors.Is(err, ErrObjectRef) {
		t.Fatal("accepted original", err)
	}
	got, err := objects.CopyHeld(t.Context(), a, key, ref)
	if err != nil || got.Generation != 9 || got.URI != "gs://fixture/"+dst {
		t.Fatal("copy", got, err)
	}
	if err = objects.Delete(t.Context(), a, key, got); !errors.Is(err, ErrObjectRef) {
		t.Fatal("ungated delete", err)
	}
}
func TestHeldAudioOnlyReadableByOwningChunk(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	key := session.Key("owner", 1, sha256.Sum256([]byte("piece")))
	objects := SessionObjects{Bucket: "fixture", Namespace: "batch_pipeline_dev"}
	name := heldPrefix(objects.audioName(a, key))
	objects.Objects = &gcs.ObjectsService{}
	ref := session.ObjectRef{URI: "gs://fixture/" + name, Generation: 9}
	if loc, err := objects.reference(a, key, ref, false); err != nil || loc.name != name {
		t.Fatal("held reference", err)
	}
	for _, other := range []session.IdempotencyKey{session.OriginalKey("upload", 1), session.Key("owner", 2, sha256.Sum256([]byte("piece")))} {
		if _, err := objects.reference(a, other, ref, false); !errors.Is(err, ErrObjectRef) {
			t.Fatal("wrong chunk", err)
		}
	}
	if _, err := objects.reference(queuetest.Admitting(t, "other"), key, ref, false); !errors.Is(err, ErrObjectRef) {
		t.Fatal("wrong owner", err)
	}
	if err := objects.Delete(t.Context(), a, key, ref); !errors.Is(err, ErrObjectRef) {
		t.Fatal("ungated delete", err)
	}
}
