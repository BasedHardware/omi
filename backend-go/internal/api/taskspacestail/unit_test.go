package taskspacestail

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestInventory(t *testing.T) {
	t.Parallel()
	u := Unit(Dependencies{})
	if len(u.Routes) != 21 {
		t.Fatalf("routes = %d", len(u.Routes))
	}
	seen := map[string]bool{
		"GET /v1/task-integrations": true, "GET /v1/task-integrations/default": true,
		"GET /v1/task-intelligence/debug/evaluations/{evaluation_id}": true,
		"POST /v1/task-intelligence/interventions":                    true, "POST /v1/task-intelligence/feedback": true,
		"POST /v1/task-intelligence/outcomes": true, "PUT /v1/task-intelligence/context-snapshot": true,
		"PUT /v1/task-intelligence/open-loop-snapshot": true, "GET /v1/spaces/{sid}/changes": true, "GET /v1/wrapped/{year}": true,
	}
	expected := map[string]bool{
		"PUT /v1/task-integrations/default":                        true,
		"PUT /v1/task-integrations/{app_key}":                      true,
		"DELETE /v1/task-integrations/{app_key}":                   true,
		"GET /v1/task-integrations/{app_key}/oauth-url":            true,
		"POST /v1/task-integrations/{app_key}/tasks":               true,
		"GET /v1/task-integrations/asana/workspaces":               true,
		"GET /v1/task-integrations/asana/projects/{workspace_gid}": true,
		"GET /v1/task-integrations/clickup/teams":                  true,
		"GET /v1/task-integrations/clickup/spaces/{team_id}":       true,
		"GET /v1/task-integrations/clickup/lists/{space_id}":       true,
		"GET /v2/integrations/todoist/callback":                    true,
		"GET /v2/integrations/asana/callback":                      true,
		"GET /v2/integrations/google-tasks/callback":               true,
		"GET /v2/integrations/clickup/callback":                    true,
		"GET /v1/what-matters-now":                                 true,
		"POST /v1/what-matters-now/evaluate":                       true,
		"POST /v2/candidate-integrations/sweep":                    true,
		"GET /v1/spaces/{sid}/snapshot":                            true,
		"POST /v1/spaces/{sid}/mutations":                          true,
		"POST /v1/spaces/{sid}/cursors":                            true,
		"POST /v1/wrapped/{year}/generate":                         true,
	}
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		if !expected[key] || seen[key] || r.Policy.Effect == apix.EffectUnclassified {
			t.Errorf("duplicate or unclassified %s", key)
		}
		seen[key] = true
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, endpoint := range []string{"mutations", "cursors", "snapshot"} {
		method := http.MethodPost
		if endpoint == "snapshot" {
			method = http.MethodGet
		}
		req := httptest.NewRequestWithContext(t.Context(), method, "/v1/spaces/owner/"+endpoint, strings.NewReader("{"))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != 503 || !strings.Contains(w.Body.String(), "spaces_sync_api_disabled") {
			t.Fatal(w.Code, w.Body)
		}
	}
}

func TestPythonPageSignature(t *testing.T) {
	t.Parallel()
	s := Spaces{Secret: []byte(strings.Repeat("x", 32))}
	sig, problem := s.signature(SnapshotQuery{SID: "owner", Since: 7}, Address{"note", "🦉&"})
	if problem != nil || sig != "be629db94074e77625894c01f4c5a287a13f60ae36f0ce6cea5ad8328f216df6" {
		t.Fatal(sig, problem)
	}
}

func TestValidation(t *testing.T) {
	t.Parallel()
	kit := apitest.Open(t, Unit(Dependencies{Spaces: Spaces{Enabled: true}}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct{ method, path, payload string }{
		{http.MethodPut, root + "default", "{}"},
		{http.MethodPut, root + "asana", `{"connected":null}`},
		{http.MethodPut, root + "asana", `{"access_token":false}`},
		{http.MethodPost, root + "asana/tasks", `{"title":5}`},
		{http.MethodPost, "/v1/what-matters-now/evaluate", `{"material_hint":"bad id"}`},
		{http.MethodPost, "/v1/what-matters-now/evaluate", `{"unknown":1}`},
		{http.MethodGet, "/v1/what-matters-now?device_id=", ""},
		{http.MethodPost, "/v1/wrapped/abc/generate", ""},
		{http.MethodGet, "/v1/spaces/owner/snapshot?limit=501", ""},
		{http.MethodGet, "/v1/spaces/owner/snapshot?since=-1", ""},
		{http.MethodPost, "/v1/spaces/owner/cursors", `{"device_id":"a","last_seq":-1}`},
		{http.MethodPost, "/v1/spaces/owner/cursors", `{"device_id":"a","last_seq":1,"extra":2}`},
		{http.MethodPost, "/v1/spaces/owner/mutations", `{"entity":"note","entity_id":"1","base_revision":true,"client_mutation_id":"m","operation":{"type":"delete"}}`},
		{http.MethodPost, "/v1/spaces/owner/mutations", `{"entity":"note","entity_id":"1","base_revision":1,"client_mutation_id":"m","operation":{"type":"patch","fields":{"x":{"$bytes":"!"}}}}`},
	} {
		req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.payload))
		req.Header.Set("Authorization", apitest.Bearer("owner-validation"))
		res := httptest.NewRecorder()
		kit.Handler().ServeHTTP(res, req)
		if res.Code != 422 {
			t.Errorf("%s %s = %d %s", tc.method, tc.path, res.Code, res.Body)
		}
	}
}
