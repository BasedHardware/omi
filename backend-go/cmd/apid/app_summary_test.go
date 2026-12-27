package main

import (
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestAppSummaryOutsideProduction(t *testing.T) {
	files, err := filepath.Glob("../../deploy/apid/routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatalf("route lists: %v", err)
	}
	for _, file := range append(files, "../../deploy/apid/values-prod.yaml") {
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if strings.Contains(string(data), "app-summary") || strings.Contains(string(data), "/v1/summary-app-ids") {
			t.Errorf("app-summary selected in %s", file)
		}
	}
}

func TestAppSummaryRegistryAuth(t *testing.T) {
	for _, key := range []string{"", apitest.TestAdminKey} {
		t.Setenv("ADMIN_KEY", key)
		auth := make(apix.Authenticators)
		if err := new(batch).configureRegistryAuth(t.Context(), auth, []string{"app-summary"}, "demo-summary"); err != nil {
			t.Fatal(err)
		}
		h := http.Header{"Secret-Key": {apitest.TestAdminKey, "wrong"}, "X-Admin-Key": {"wrong"}}
		input := apix.Input{URLPath: "/v1/summary-app-ids", Method: "GET", Header: h.Get, HeaderValues: h.Values, Path: func(string) string { return "" }}
		_, denied := auth[apix.AuthAdminKey].Authenticate(t.Context(), apix.AuthAdminKey, input)
		if key == "" {
			if denied == nil || denied.Status != 403 || denied.Detail != "Forbidden" {
				t.Fatal("expected forbidden without configured key")
			}
		} else if denied != nil {
			t.Fatal("first secret-key should be accepted")
		}
	}
}
