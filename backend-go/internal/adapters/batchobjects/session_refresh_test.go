package batchobjects

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// TestRefreshReplacesOnlyTheStagedGeneration: a refresh writes over the
// referenced generation and never deletes it; if another upload replaced it
// first, the current generation is kept.
func TestRefreshReplacesOnlyTheStagedGeneration(t *testing.T) {
	for name, current := range map[string]string{"replaces": "41", "already replaced": "43"} {
		t.Run(name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch r.Method {
				case http.MethodPost:
					if r.URL.Query().Get("ifGenerationMatch") != "41" {
						t.Error("unconditional overwrite")
					}
					if _, err := io.Copy(io.Discard, r.Body); err != nil {
						t.Error(err)
					}
					if current != "41" {
						http.Error(w, "replaced", http.StatusPreconditionFailed)
						return
					}
					current = "42"
				case http.MethodGet:
				default:
					t.Errorf("unexpected %s", r.Method)
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := io.WriteString(w, `{"generation":"`+current+`"}`); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			objects := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "test", Codec: crypt.New(strings.Repeat("a", 32))}
			key := session.IdempotencyKey(strings.Repeat("b", 64))
			ref := session.ObjectRef{URI: "gs://fixture/" + objects.prefix("owner", key) + "audio", Generation: 41}
			got, err := objects.Refresh(t.Context(), queuetest.Admitting(t, "owner"), key, ref, []byte("clip"))
			want := map[string]int64{"replaces": 42, "already replaced": 43}[name]
			if err != nil || got != (session.ObjectRef{URI: ref.URI, Generation: want}) {
				t.Fatalf("refresh = %+v, %v; want generation %d", got, err, want)
			}
		})
	}
}
