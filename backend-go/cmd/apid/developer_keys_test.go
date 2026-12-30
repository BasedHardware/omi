package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The combined server must use the inventory bearer challenge, even when
// the normal Firebase verifier is also installed.
func TestDeveloperInventoryAdmission(t *testing.T) {
	values, err := os.ReadFile("../../deploy/apid/values-prod.yaml")
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(values), "developer-keys") {
		t.Fatal("inventory selected in production")
	}
	fs := docstoretest.Open(t)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(fs.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("APID_DELETION_MARKER_CACHE", "off")
	b := new(batch)
	t.Cleanup(func() {
		if closeErr := b.close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	server, err := b.server(t.Context(), options{mode: ModeReadOnly, names: []string{"developer-keys"}}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/v1/dev/keys", "/v1/mcp/keys", "/v1/mcp/keys/scopes"} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
		got := httptest.NewRecorder()
		server.Handler().ServeHTTP(got, req)
		if got.Code != 401 || got.Header().Get("WWW-Authenticate") != "Bearer" {
			t.Errorf("%s: %d %v", path, got.Code, got.Header())
		}
	}
}
