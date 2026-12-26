package batchobjects

import (
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The bucket deletes by age. A renewed copy is a new one under the same name.
func TestRenewGivesTheCopyANewAge(t *testing.T) {
	key := session.OriginalKey("content", 1)
	for name, tc := range map[string]struct {
		current int64 // the copy under the name, zero for none
		held    bool  // it is under a hold
		parts   int   // answers before the last one
		status  int   // a failure of the bucket itself
		lookup  int   // a failure of the lookup
		want    int64
		wantErr error
	}{
		"renewed":                         {current: 41, want: 99},
		"in several steps":                {current: 41, parts: 2, want: 99},
		"renewed before, reply lost":      {current: 98, want: 98},
		"gone":                            {},
		"no access":                       {current: 41, status: http.StatusForbidden, wantErr: ErrStorageCall},
		"under a hold":                    {current: 41, held: true, status: http.StatusForbidden, want: 41},
		"refused, and gone since":         {status: http.StatusForbidden, wantErr: ErrStorageCall},
		"storage unavailable":             {current: 41, status: http.StatusServiceUnavailable, wantErr: ErrStorageCall},
		"replaced, and the lookup failed": {current: 98, lookup: http.StatusServiceUnavailable, wantErr: ErrStorageCall},
	} {
		t.Run(name, func(t *testing.T) {
			steps := 0
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				q := r.URL.Query()
				w.Header().Set("Content-Type", "application/json")
				var answer string
				switch {
				case r.Method == http.MethodGet && tc.lookup != 0:
					http.Error(w, "bucket", tc.lookup)
					return
				case r.Method == http.MethodGet && tc.current == 0:
					http.Error(w, "missing", http.StatusNotFound)
					return
				case r.Method == http.MethodGet:
					answer = fmt.Sprintf(`{"generation":"%d","temporaryHold":%t}`, tc.current, tc.held)
				case !strings.Contains(r.URL.Path, "/rewriteTo/") || q.Get("sourceGeneration") != "41" || q.Get("ifGenerationMatch") != "41":
					t.Errorf("not a guarded copy: %s %s", r.Method, r.URL)
				case tc.status != 0:
					http.Error(w, "bucket", tc.status)
					return
				case tc.current == 0:
					http.Error(w, "missing", http.StatusNotFound)
					return
				case tc.current != 41:
					http.Error(w, "generation", http.StatusPreconditionFailed)
					return
				case steps < tc.parts:
					if steps > 0 && q.Get("rewriteToken") != "more" {
						t.Errorf("step %d starts again", steps)
					}
					steps++
					answer = `{"done":false,"rewriteToken":"more"}`
				default:
					answer = `{"done":true,"resource":{"generation":"99"}}`
				}
				if _, err := io.WriteString(w, answer); err != nil {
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
			old := session.ObjectRef{URI: "gs://fixture/" + store.prefix("owner", key) + "audio", Generation: 41}
			got, err := store.Renew(t.Context(), a, key, old)
			if !errors.Is(err, tc.wantErr) || got.Generation != tc.want || (tc.want != 0) != (got.URI == old.URI) {
				t.Fatalf("%+v %v", got, err)
			}
			if _, err := store.Renew(t.Context(), a, key, session.ObjectRef{URI: "gs://fixture/elsewhere/audio", Generation: 41}); !errors.Is(err, ErrObjectRef) {
				t.Fatalf("a copy outside the owner's staging: %v", err)
			}
		})
	}
}
