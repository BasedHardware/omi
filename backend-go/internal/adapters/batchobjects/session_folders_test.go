package batchobjects

import (
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
)

// Python reads the same file in backend/tests/unit/test_session_audio_folders.py.
func TestSessionFoldersMatchPython(t *testing.T) {
	raw, err := os.ReadFile("testdata/session_folders.json")
	if err != nil {
		t.Fatal(err)
	}
	var shared struct {
		UID       string    `json:"uid"`
		Namespace string    `json:"namespace"`
		Folders   [2]string `json:"owner_folders"`
	}
	if err := json.Unmarshal(raw, &shared); err != nil {
		t.Fatal(err)
	}
	for i, root := range SessionRoots(shared.Namespace) {
		if got := root + hashID(shared.UID) + "/"; got != shared.Folders[i] {
			t.Errorf("folder %d = %s, want %s", i, got, shared.Folders[i])
		}
	}
}

// folderBucket is a versioned bucket with one generation of each object. It records every call
// and answers the ones in refuse with their status instead.
type folderBucket struct {
	mu      sync.Mutex
	objects map[string]bool
	refuse  map[string]int
	calls   []string
}

func (b *folderBucket) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	b.mu.Lock()
	defer b.mu.Unlock()
	_, object, _ := strings.Cut(r.URL.Path, "/o/")
	call := "delete " + object
	if r.Method == http.MethodGet {
		call = "list " + r.URL.Query().Get("prefix")
	}
	b.calls = append(b.calls, call)
	if status := b.refuse[call]; status != 0 {
		w.WriteHeader(status)
		return
	}
	if r.Method == http.MethodDelete {
		if !b.objects[object] {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		delete(b.objects, object)
		w.WriteHeader(http.StatusNoContent)
		return
	}
	page := gcs.Objects{}
	for _, name := range slices.Sorted(maps.Keys(b.objects)) {
		if strings.HasPrefix(name, r.URL.Query().Get("prefix")) {
			page.Items = append(page.Items, &gcs.Object{Name: name, Generation: 7})
		}
	}
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(page); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
	}
}

func (b *folderBucket) left() []string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return slices.Sorted(maps.Keys(b.objects))
}

func openFolders(t *testing.T, names ...string) (SessionObjects, *folderBucket) {
	t.Helper()
	bucket := &folderBucket{objects: map[string]bool{}, refuse: map[string]int{}}
	for _, name := range names {
		bucket.objects[name] = true
	}
	server := httptest.NewServer(bucket)
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev"}, bucket
}

func never() bool  { return false }
func always() bool { return true }

func TestErasureIsDoneOnlyWhenBothFoldersAreClean(t *testing.T) {
	const staging, waiting = "batch-pipeline/batch_pipeline_dev/session-staging/owners/", "batch-pipeline/batch_pipeline_dev/session-waiting/owners/"
	chunk, next := strings.Repeat("a", 64), strings.Repeat("b", 64)
	owner, other := hashID("owner")+"/", hashID("other")+"/"
	var all []string
	for _, root := range []string{staging, waiting} {
		all = append(all, root+owner+chunk+"/audio", root+owner+next+"/audio", root+other+chunk+"/audio")
	}
	for scope, tc := range map[string]struct {
		chunk string
		kept  func(name string) bool
	}{
		"one recording": {chunk, func(name string) bool { return !strings.Contains(name, owner+chunk) }},
		"the account":   {"", func(name string) bool { return strings.Contains(name, other) }},
	} {
		listed := owner
		if tc.chunk != "" {
			listed += tc.chunk + "/"
		}
		want := slices.DeleteFunc(slices.Sorted(slices.Values(all)), func(name string) bool { return !tc.kept(name) })
		for name, failure := range map[string]struct {
			call   string
			status int
			err    error
		}{
			"nothing fails":               {},
			"first folder's list fails":   {"list " + staging + listed, http.StatusServiceUnavailable, ErrStagingList},
			"second folder's list fails":  {"list " + waiting + listed, http.StatusServiceUnavailable, ErrStagingList},
			"second folder is forbidden":  {"list " + waiting + listed, http.StatusForbidden, ErrStagingList},
			"held file in first folder":   {"delete " + staging + owner + chunk + "/audio", http.StatusForbidden, ErrStagingDelete},
			"held file in second folder":  {"delete " + waiting + owner + chunk + "/audio", http.StatusForbidden, ErrStagingDelete},
			"first folder's delete fails": {"delete " + staging + owner + chunk + "/audio", http.StatusServiceUnavailable, ErrStagingDelete},
			"second folder delete fails":  {"delete " + waiting + owner + chunk + "/audio", http.StatusServiceUnavailable, ErrStagingDelete},
		} {
			t.Run(scope+"/"+name, func(t *testing.T) {
				objects, bucket := openFolders(t, all...)
				if failure.call != "" {
					bucket.refuse[failure.call] = failure.status
					for range 2 {
						gone, err := objects.RemoveStaged(t.Context(), "owner", tc.chunk, never)
						if gone || !errors.Is(err, failure.err) {
							t.Fatalf("erasure with a failure: gone=%t %v, want %v", gone, err, failure.err)
						}
					}
					delete(bucket.refuse, failure.call)
				}
				if gone, err := objects.RemoveStaged(t.Context(), "owner", tc.chunk, never); !gone || err != nil {
					t.Fatalf("erasure: gone=%t %v", gone, err)
				}
				if left := bucket.left(); !slices.Equal(left, want) {
					t.Fatalf("left %v\nwant %v", left, want)
				}
			})
		}
	}
}

// An empty second folder costs one list, of the same keys as the first.
func TestErasureListsTheSecondFolderOnce(t *testing.T) {
	chunk := strings.Repeat("a", 64)
	staging := "batch-pipeline/batch_pipeline_dev/session-staging/owners/" + hashID("owner") + "/" + chunk + "/"
	waiting := "batch-pipeline/batch_pipeline_dev/session-waiting/owners/" + hashID("owner") + "/" + chunk + "/"
	objects, bucket := openFolders(t, staging+"audio")
	if gone, err := objects.RemoveStaged(t.Context(), "owner", chunk, never); !gone || err != nil {
		t.Fatalf("erasure: gone=%t %v", gone, err)
	}
	want := []string{"list " + staging, "delete " + staging + "audio", "list " + staging, "list " + waiting}
	if !slices.Equal(bucket.calls, want) {
		t.Fatalf("calls %q\nwant %q", bucket.calls, want)
	}
}

func TestErasureOutOfTimeKeepsTheSecondFolderForTheNextTry(t *testing.T) {
	waiting := "batch-pipeline/batch_pipeline_dev/session-waiting/owners/" + hashID("owner") + "/" + strings.Repeat("a", 64) + "/audio"
	objects, bucket := openFolders(t, waiting)
	if gone, err := objects.RemoveStaged(t.Context(), "owner", "", always); gone || err != nil || len(bucket.left()) != 1 {
		t.Fatalf("out of time: gone=%t %v, left %v", gone, err, bucket.left())
	}
	if gone, err := objects.RemoveStaged(t.Context(), "owner", "", never); !gone || err != nil || len(bucket.left()) != 0 {
		t.Fatalf("next try: gone=%t %v, left %v", gone, err, bucket.left())
	}
}
