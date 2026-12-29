package batchobjects

import (
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestStoredFindsOnlyTheExactGeneration(t *testing.T) {
	key := session.OriginalKey("content", 1)
	for name, tc := range map[string]struct {
		current string // the generation under the name, empty for none
		hold    string // the hold on it, as the bucket names it
		status  int    // a failure of the bucket itself
		want    session.StagedCopy
		err     error
	}{
		"stored":              {current: "42", want: session.CopyStored},
		"locked":              {current: "42", hold: "temporaryHold", want: session.CopyHeld},
		"held for an event":   {current: "42", hold: "eventBasedHold", want: session.CopyHeld},
		"deleted":             {},
		"replaced":            {current: "43"},
		"no access":           {current: "42", status: http.StatusForbidden, err: ErrStorageCall},
		"too many requests":   {current: "42", status: http.StatusTooManyRequests, err: ErrStorageCall},
		"storage unavailable": {current: "42", status: http.StatusServiceUnavailable, err: ErrStorageCall},
	} {
		t.Run(name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				q := r.URL.Query()
				if r.Method != http.MethodGet || q.Get("alt") == "media" {
					t.Errorf("not a metadata read: %s %s", r.Method, r.URL)
				}
				if tc.status != 0 {
					http.Error(w, "bucket", tc.status)
					return
				}
				if q.Get("generation") != tc.current {
					http.Error(w, "missing", http.StatusNotFound)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				object := `{"generation":"` + tc.current + `"`
				if tc.hold != "" && slices.Contains(strings.Split(q.Get("fields"), ","), tc.hold) { // the bucket sends only what was asked for
					object += `,"` + tc.hold + `":true`
				}
				if _, err := io.WriteString(w, object+"}"); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev"}
			a := queuetest.Admitting(t, "owner")
			ref := session.ObjectRef{URI: "gs://fixture/" + store.prefix("owner", key) + "audio", Generation: 42}
			got, err := store.Stored(t.Context(), a, []session.Chunk{{Key: key, Object: ref}})
			if !errors.Is(err, tc.err) || err == nil && !slices.Equal(got, []session.StagedCopy{tc.want}) {
				t.Fatalf("stored = %v %v", got, err)
			}
		})
	}
}
