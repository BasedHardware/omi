package apidreplay

import (
	"encoding/json"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDeviceDiagnostics(t *testing.T) {
	replay(t, "testdata/device-diagnostics", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		var fixture struct {
			Then struct {
				Effects []struct {
					Path   string `json:"path"`
					Digest string `json:"body_sha256"`
				} `json:"effects"`
			} `json:"then"`
		}
		if err := json.Unmarshal(e.Case, &fixture); err != nil {
			t.Fatal(err)
		}
		var mu sync.Mutex
		next := 0
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			mu.Lock()
			defer mu.Unlock()
			if next >= len(fixture.Then.Effects) || r.Method != http.MethodPost || r.URL.Path != "/upload/storage/v1/b/demo-diagnostics/o" {
				t.Errorf("unexpected write %s %s", r.Method, r.URL.Path)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			effect := fixture.Then.Effects[next]
			next++
			name, digest := deviceParts(t, r)
			if effect.Path != name || effect.Digest != digest {
				t.Errorf("write %d got %s %s want %s %s", next, name, digest, effect.Path, effect.Digest)
			}
			w.Header().Set("Content-Type", "application/json")
			if _, err := io.WriteString(w, `{"generation":"1"}`); err != nil {
				t.Error(err)
			}
		}))
		t.Cleanup(func() {
			srv.Close()
			if next != len(fixture.Then.Effects) {
				t.Errorf("got %d writes want %d", next, len(fixture.Then.Effects))
			}
		})
		client, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
		if err != nil {
			t.Fatal(err)
		}
		store := adminopstailstore.DeviceStorage{Docs: e.Docs, Objects: client.Objects, Bucket: "demo-diagnostics", Clock: e.Clock, Ticket: func() string { return "ABABABABABAB" }}
		return adminopstail.DeviceDiagnostics(store.Upload)
	})
}

func deviceParts(t *testing.T, r *http.Request) (string, string) {
	t.Helper()
	_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil {
		t.Error(err)
		return "", ""
	}
	parts := multipart.NewReader(r.Body, params["boundary"])
	var obj gcs.Object
	meta, err := parts.NextPart()
	if err != nil || json.NewDecoder(meta).Decode(&obj) != nil {
		t.Error("invalid Storage metadata")
		return "", ""
	}
	data, err := parts.NextPart()
	if err != nil || data.Header.Get("Content-Type") != "application/json" {
		t.Error("expected JSON media")
		return "", ""
	}
	raw, err := io.ReadAll(data)
	if err != nil {
		t.Error(err)
	}
	return obj.Name, hashHex(string(raw))
}
