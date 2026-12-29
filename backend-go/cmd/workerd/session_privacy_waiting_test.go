package main

import (
	"crypto/sha256"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
)

// A deleted recording or account keeps its purge, and a recording its rows, until both session
// audio folders are clean.
func TestPurgeStaysOpenUntilTheSecondFolderIsClean(t *testing.T) {
	chunk, next := strings.Repeat("a", 64), strings.Repeat("b", 64)
	name := func(root int, uid, key string) string {
		return fmt.Sprintf("%s%x/%s/audio", batchobjects.SessionRoots("batch_pipeline_dev")[root], sha256.Sum256([]byte(uid)), key)
	}
	for scope, tc := range map[string]struct {
		purge string
		left  []string
	}{
		"recording": {"", []string{name(0, "owner", next), name(1, "owner", next), name(1, "other", chunk)}},
		"account":   {"UPDATE session_privacy_purges SET conversation_id='',inferred=false", []string{name(1, "other", chunk)}},
	} {
		for _, failure := range []string{http.MethodGet, http.MethodDelete} {
			t.Run(scope+" "+failure, func(t *testing.T) {
				f := openHoldFixture(t)
				if tc.purge != "" {
					f.exec(tc.purge)
				}
				var mu sync.Mutex
				refuse := true
				stored := map[string]bool{name(1, "other", chunk): true}
				for root := range 2 {
					stored[name(root, "owner", chunk)], stored[name(root, "owner", next)] = true, true
				}
				server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					mu.Lock()
					defer mu.Unlock()
					_, object, _ := strings.Cut(r.URL.Path, "/o/")
					prefix := r.URL.Query().Get("prefix")
					if refuse && r.Method == failure && strings.Contains(object+prefix, "/session-waiting/") {
						w.WriteHeader(http.StatusForbidden)
						return
					}
					if r.Method == http.MethodDelete {
						delete(stored, object)
						w.WriteHeader(http.StatusNoContent)
						return
					}
					var items []string
					for object := range stored {
						if strings.HasPrefix(object, prefix) {
							items = append(items, fmt.Sprintf(`{"name":%q,"generation":"7"}`, object))
						}
					}
					w.Header().Set("Content-Type", "application/json")
					if _, err := fmt.Fprintf(w, `{"items":[%s]}`, strings.Join(items, ",")); err != nil {
						t.Error(err)
					}
				}))
				t.Cleanup(server.Close)
				client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
				if err != nil {
					t.Fatal(err)
				}
				f.purger.objects.Objects = client.Objects
				left := func() []string {
					mu.Lock()
					defer mu.Unlock()
					return slices.Sorted(maps.Keys(stored))
				}
				state := func() (finished bool, reason string) {
					if err := f.pool.QueryRow(t.Context(), "SELECT finished_at IS NOT NULL,COALESCE(wait_reason,'') FROM session_privacy_purges").Scan(&finished, &reason); err != nil {
						t.Fatal(err)
					}
					return finished, reason
				}
				for range 2 {
					if err := f.pass(); err == nil {
						t.Fatal("a failure in the second folder was lost")
					}
					if finished, reason := state(); finished || reason != "storage_error" || !slices.Contains(left(), name(1, "owner", chunk)) {
						t.Fatalf("after a failure in the second folder: finished=%t reason=%q", finished, reason)
					}
					if _, transcripts := f.kept(); transcripts != 1 {
						t.Fatal("the row that names the second copy is gone")
					}
					// The gate of a failed erase stays until it expires. Do not wait for that here.
					if _, err := f.db.Raw.Doc(eraseGatePath).Delete(t.Context()); err != nil {
						t.Fatal(err)
					}
				}
				mu.Lock()
				refuse = false
				mu.Unlock()
				if err := f.pass(); err != nil {
					t.Fatal(err)
				}
				finished, _ := state()
				if !finished || !slices.Equal(left(), slices.Sorted(slices.Values(tc.left))) {
					t.Fatalf("finished=%t, left %v\nwant %v", finished, left(), tc.left)
				}
			})
		}
	}
}
