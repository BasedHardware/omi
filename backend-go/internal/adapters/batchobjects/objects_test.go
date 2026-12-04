package batchobjects

import (
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func fixture(t *testing.T, handler http.HandlerFunc) Store {
	t.Helper()
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	service, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return Store{Objects: service.Objects, Bucket: "batch-fixture", Namespace: "batch_pipeline_dev", SyncBucket: "sync-fixture"}
}

func TestGenerationMatchedDeleteLeavesReplacement(t *testing.T) {
	t.Parallel()
	var calls atomic.Int32
	store := fixture(t, func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.Method != http.MethodDelete || r.URL.Query().Get("generation") != "17" || r.URL.Query().Get("ifGenerationMatch") != "17" {
			t.Error("delete lacked the exact pinned generation and precondition")
		}
		w.WriteHeader(http.StatusPreconditionFailed)
	})
	artifact := batch.Artifact{Key: batch.UnitKey{OwnerID: "owner"}, Object: batch.ObjectRef{
		URI: "gs://batch-fixture/" + store.ownerRoot("owner") + "audio/object#17", Generation: 17,
	}}
	guard := queue.GuardedForTest(t, "owner", "key")
	if err := store.Delete(t.Context(), guard, artifact); err != nil {
		t.Fatal(err)
	}
	for _, uri := range []string{
		"gs://not-batch/" + store.ownerRoot("owner") + "audio/object",
		"gs://batch-fixture/" + store.ownerRoot("other") + "audio/object",
		"gs://batch-fixture/" + store.ownerRoot("owner") + "%2e%2e/object",
		"gs://batch-fixture/" + store.ownerRoot("owner") + "audio/object#18",
	} {
		artifact.Object.URI = uri
		if err := store.Delete(t.Context(), guard, artifact); !errors.Is(err, ErrObjectRef) {
			t.Fatalf("unsafe reference accepted: %v", err)
		}
	}
	if calls.Load() != 1 {
		t.Fatal("an invalid reference made a storage call")
	}
}

func TestPrefixEraseEnumeratesVersionsAndVerifiesEmpty(t *testing.T) {
	t.Parallel()
	var listings, deletes atomic.Int32
	root := (Store{Namespace: "batch_pipeline_dev"}).ownerRoot("owner") + "go/"
	store := fixture(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodDelete {
			deletes.Add(1)
			if r.URL.Query().Get("generation") != "19" || r.URL.Query().Get("ifGenerationMatch") != "19" {
				t.Error("orphan delete did not pin its listed generation")
			}
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if r.URL.Query().Get("prefix") != root || r.URL.Query().Get("versions") != "true" {
			t.Error("list failed to include all versions of the exact prefix")
		}
		w.Header().Set("Content-Type", "application/json")
		reply := "{}"
		switch listings.Add(1) {
		case 1:
			reply = `{"nextPageToken":"next"}`
		case 2:
			if r.URL.Query().Get("pageToken") != "next" {
				t.Error("empty intermediate page was treated as final")
			}
			reply = `{"items":[{"name":"` + root + `1/unit/result","generation":"19"}]}`
		}
		if _, err := io.Copy(w, strings.NewReader(reply)); err != nil {
			t.Error(err)
		}
	})
	scope := batch.EraseScope{Kind: batch.EraseAccount, Owner: batch.Owner{ID: "owner"}}
	a := queue.AdmittingForTest(t, "owner")
	if err := store.DeletePrefix(t.Context(), a, scope, "gs://batch-fixture/"+root); err != nil {
		t.Fatal(err)
	}
	if listings.Load() != 3 || deletes.Load() != 1 {
		t.Fatalf("list calls = %d, delete calls = %d", listings.Load(), deletes.Load())
	}
	scope.Kind, scope.Owner.Epoch, scope.PrivacyGeneration = batch.EraseProtection, 1, 1
	if err := store.DeletePrefix(t.Context(), a, scope, "gs://batch-fixture/"+root+"1/"); !errors.Is(err, ErrObjectRef) {
		t.Fatalf("protection erased its newly admitted generation: %v", err)
	}
}
