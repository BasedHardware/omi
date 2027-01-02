package apidreplay

import (
	"bytes"
	"encoding/json"
	"io"
	"maps"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDeviceDiagnosticsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "device-diagnostics"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		var record struct {
			Given struct {
				Ticket           string                     `json:"ticket"`
				DeletionAtTicket map[string]json.RawMessage `json:"deletion_at_ticket"`
				FailUpload       string                     `json:"fail_upload"`
				Objects          map[string]struct {
					Text string `json:"text"`
				} `json:"objects"`
			} `json:"given"`
			When struct {
				Headers [][2]string `json:"headers"`
			} `json:"when"`
			Then struct {
				Objects map[string][]byte `json:"diagnostic_objects"`
			} `json:"then"`
		}
		if err := json.Unmarshal(e.Raw, &record); err != nil {
			t.Fatal(err)
		}
		const bucket = "omi-private-cloud-sync"
		objects := map[string][]byte{}
		for key, v := range record.Given.Objects {
			objects[strings.TrimPrefix(key, bucket+"/")] = []byte(v.Text)
		}
		// Owner isolation rewrites paths, but cannot see inside the base64 index.
		for _, pair := range record.When.Headers {
			uid, ok := strings.CutPrefix(pair[1], "Bearer synthetic-")
			if !ok {
				uid, ok = strings.CutPrefix(pair[1], "Bearer "+apitest.TestAdminKey)
			}
			if ok {
				for key, data := range record.Then.Objects {
					if strings.HasPrefix(key, "diagnostics/tickets/") {
						record.Then.Objects[key] = bytes.ReplaceAll(data, []byte(caseUID), []byte(uid))
					}
				}
			}
		}
		var mu sync.Mutex
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method != http.MethodPost || r.URL.Path != "/upload/storage/v1/b/"+bucket+"/o" || r.URL.Query().Get("uploadType") != "multipart" {
				t.Errorf("unexpected storage request %s %s", r.Method, r.URL.Path)
			}
			_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
			if err != nil {
				t.Error(err)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			reader := multipart.NewReader(r.Body, params["boundary"])
			meta, err := reader.NextPart()
			if err != nil {
				t.Error(err)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			var obj gcs.Object
			if err = json.NewDecoder(meta).Decode(&obj); err != nil {
				t.Error(err)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			part, err := reader.NextPart()
			if err != nil {
				t.Error(err)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			if part.Header.Get("Content-Type") != "application/json" {
				t.Error("bundle content type")
			}
			body, err := io.ReadAll(part)
			if err != nil {
				t.Error(err)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			target := "bundle"
			if strings.HasPrefix(obj.Name, "diagnostics/tickets/") {
				target = "index"
			}
			if target == record.Given.FailUpload {
				w.WriteHeader(http.StatusForbidden)
				return
			}
			mu.Lock()
			objects[obj.Name] = body
			mu.Unlock()
			w.Header().Set("Content-Type", "application/json")
			if _, err := w.Write([]byte("{}")); err != nil {
				t.Error(err)
			}
		}))
		t.Cleanup(func() {
			server.Close()
			if !maps.EqualFunc(objects, record.Then.Objects, bytes.Equal) {
				t.Errorf("object bytes differ from Python: %v", objects)
			}
		})
		service, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(server.URL+"/storage/v1/"))
		if err != nil {
			t.Fatal(err)
		}
		store := adminopstailstore.DeviceStorage{Docs: e.Docs, Objects: service.Objects, Bucket: bucket, Clock: e.Clock, Ticket: func() string {
			e.Emulator.seed(t, record.Given.DeletionAtTicket)
			return record.Given.Ticket
		}}
		return adminopstail.DeviceDiagnostics(store.Upload)
	})
}
