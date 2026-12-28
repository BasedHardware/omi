package main

import (
	"context"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type previousDeveloper struct{}

func (previousDeveloper) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return apix.Principal{Tenant: "developer"}, nil
}

func TestAppIntegrationSelection(t *testing.T) {
	for _, unit := range []string{"app-tasks", "app-notification"} {
		auth := make(apix.Authenticators)
		auth[apix.AuthDevAPIKey] = previousDeveloper{}
		b := new(batch)
		b.configureRouteAuth(auth, []string{unit})
		verify := auth[apix.AuthDevAPIKey]
		in := apix.Input{Path: func(string) string { return "a" }, Query: func(string) []string { return nil }, Method: http.MethodGet, URLPath: "/v1/developer/cards"}
		principal, denied := verify.Authenticate(t.Context(), apix.AuthDevAPIKey, in)
		if denied != nil || principal.Tenant != "developer" {
			t.Fatal("developer authenticator replaced")
		}
		in.URLPath = "/v2/integrations/a/tasks"
		if unit == "app-notification" {
			in.Method = http.MethodPost
			in.URLPath = "/v2/integrations/a/notification"
		}
		_, denied = verify.Authenticate(t.Context(), apix.AuthDevAPIKey, in)
		if denied == nil || denied.Status != http.StatusUnprocessableEntity {
			t.Fatal("missing integration parameters should be validated before credentials")
		}
	}
}

func TestAppIntegrationsOutsideProduction(t *testing.T) {
	files, err := filepath.Glob("../../deploy/apid/routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatalf("route lists: %v", err)
	}
	for _, file := range append(files, "../../deploy/apid/values-prod.yaml") {
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		for _, key := range []string{"app-tasks", "app-notification", "/v2/integrations/{app_id}/tasks", "/v2/integrations/{app_id}/notification"} {
			if strings.Contains(string(data), key) {
				t.Errorf("%q selected in %s", key, file)
			}
		}
	}
}
