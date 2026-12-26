package apidreplay

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDeviceTicket(t *testing.T) {
	key, err := apix.NewAdminKey(apitest.TestAdminKey, false)
	if err != nil {
		t.Fatal(err)
	}
	replay(t, "testdata/device-diagnostics-read", mountTicket, func(d *apitest.Deps) {
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthAdminKey] = supportadmin.TicketAuth{Authenticator: key}
	})
}

func mountTicket(t *testing.T, e env) apix.Unit {
	t.Helper()
	var f struct {
		Given struct {
			Providers []struct {
				Match struct {
					Path string `json:"path"`
				} `json:"match"`
				Respond struct {
					JSON   json.RawMessage `json:"json"`
					Status int             `json:"status"`
				} `json:"respond"`
			} `json:"providers"`
		} `json:"given"`
		Then struct {
			Effects []struct {
				Path string `json:"path"`
			} `json:"effects"`
		} `json:"then"`
	}
	if err := json.Unmarshal(e.Case, &f); err != nil {
		t.Fatal(err)
	}
	var count atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(count.Add(1)) - 1
		path := r.URL.EscapedPath()
		if r.URL.Query().Get("alt") == "media" {
			path = "/download" + path
		}
		if r.Method != http.MethodGet || i >= len(f.Then.Effects) || path != f.Then.Effects[i].Path || path != f.Given.Providers[i].Match.Path {
			t.Errorf("unexpected object read %d %s", i, path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		response := f.Given.Providers[i].Respond
		w.Header().Set("Content-Type", "application/json")
		if response.Status > 0 {
			w.WriteHeader(response.Status)
		}
		if _, writeErr := w.Write(response.JSON); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	t.Cleanup(func() {
		srv.Close()
		if int(count.Load()) != len(f.Then.Effects) {
			t.Error("unexpected read count")
		}
	})
	service, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	reader, err := supportadminstore.NewDiagnostics(supportadminstore.TicketObjects{Objects: service.Objects, Bucket: "demo-diagnostics"})
	if err != nil {
		t.Fatal(err)
	}
	return supportadmin.DeviceTicket(reader.ReadTicket)
}
