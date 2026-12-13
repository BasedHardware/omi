package appstailstore_test

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mount(t *testing.T, p appstail.Ports) http.Handler {
	t.Helper()
	unit := appstail.Unit(p)
	if len(unit.Routes) != 25 {
		t.Fatal(len(unit.Routes))
	}
	return apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
}

func send(t *testing.T, h http.Handler, method, path, who, payload string, want int, contains ...string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, "/v1/"+path, strings.NewReader(payload))
	req.Header.Set("Content-Type", "application/json")
	if path == "app/thumbnails" {
		req.Header.Set("Content-Type", "multipart/form-data; boundary=thumb")
	}
	switch who {
	case "admin":
		req.Header.Set("Secret-Key", apitest.TestAdminKey)
	case "wrong":
		req.Header.Set("Secret-Key", "wrong")
	case "plugin":
		req.Header.Set("Authorization", "Bearer grant")
	case "":
	default:
		req.Header.Set("Authorization", apitest.Bearer(who))
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	if w.Code != want {
		t.Fatalf("%s %s got %d want %d: %s", method, path, w.Code, want, w.Body.String())
	}
	for _, part := range contains {
		if !strings.Contains(w.Body.String(), part) {
			t.Fatalf("%s missing %q in %s", path, part, w.Body.String())
		}
	}
	return w
}

func TestValidation(t *testing.T) {
	h := mount(t, appstail.Ports{})
	for _, tc := range []struct{ method, path, who, payload string }{
		{"POST", "apps/tester", "admin", `{"uid":"a","apps":[]}`},
		{"POST", "apps/tester", "admin", `{"uid":"a","apps":[3]}`},
		{"POST", "apps/tester/access", "admin", `{"uid":"a"}`},
		{"DELETE", "apps/tester/access", "admin", "{"},
		{"PATCH", "apps/a/popular?value=maybe", "admin", ""},
		{"POST", "apps/a/approve", "admin", ""},
		{"POST", "apps/a/reject", "admin", ""},
		{"GET", "personas/twitter/profile", "fixture-actor", ""},
		{"GET", "personas/twitter/verify-ownership?username=u", "fixture-actor", ""},
		{"GET", "apps/mcp/callback?code=a", "", ""},
		{"POST", "apps/migrate-owner", "fixture-actor", ""},
		{"POST", "apps/mcp", "fixture-actor", `{"name":" ","mcp_server_url":"x"}`},
		{"POST", "apps/mcp", "fixture-actor", `{"name":"x","mcp_server_url":"///"}`},
		{"POST", "app/thumbnails", "fixture-actor", ""},
	} {
		t.Run(tc.method+" "+tc.path, func(t *testing.T) { send(t, h, tc.method, tc.path, tc.who, tc.payload, 422) })
	}
}

func TestAuthorization(t *testing.T) {
	h := mount(t, appstail.Ports{})
	send(t, h, "GET", "apps/public/unapproved", "wrong", "", 403)
	send(t, h, "GET", "personas", "", "", 401)
	send(t, h, "POST", "apps/migrate-owner?old_id=fixture-user", "fixture-user", "", 400)
	send(t, h, "POST", "apps/migrate-owner?old_id=other", "fixture-user", "", 403)
	send(t, h, "POST", "apps/mcp", "fixture-user", `{"name":"a","mcp_server_url":"b"}`, 503)
}
