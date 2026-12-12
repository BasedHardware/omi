package searchtools_test

import (
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestValidation(t *testing.T) {
	kit := apitest.Open(t, searchtools.Unit(searchtools.Ports{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct {
		method, path, body string
		status             int
	}{
		{"GET", "/v1/tools/conversations?limit=5001", "", 422},
		{"GET", "/v1/tools/conversations?offset=-1", "", 422},
		{"GET", "/v1/tools/conversations?include_transcript=maybe", "", 422},
		{"GET", "/v1/tools/action-items?limit=501", "", 422},
		{"GET", "/v1/tools/action-items?completed=2", "", 422},
		{"GET", "/v1/tools/memories?view=archive", "", 422},
		{"GET", "/v1/tools/memories?as_of=bad", "", 422},
		{"POST", "/v1/tools/conversations/search", "{}", 422},
		{"POST", "/v1/tools/conversations/search", `{"query":"","transcript_query":""}`, 422},
		{"POST", "/v1/tools/conversations/search", `{"query":"x","transcript_cursor":"` + strings.Repeat("z", 4097) + `"}`, 422},
		{"POST", "/v1/tools/conversations/search-chunks", `{"query":"x","limit":31}`, 422},
		{"POST", "/v1/tools/memories/search", `{"query":"x","limit":0}`, 422},
		{"POST", "/v1/tools/conversations/search", `{"query":"topic","limit":null}`, 422},
		{"POST", "/v1/tools/memories/search", `{"query":null}`, 422},
		{"POST", "/v1/tools/memories/search", `{"query":"x","as_of":"2026-03-01T00:00:00"}`, 422},
		{"POST", "/v1/tools/action-items", "{}", 422},
		{"PATCH", "/v1/tools/action-items/id", `{"completed":[]}`, 422},
		{"POST", "/v1/tools/calendar-events", `{"title":"test","start_time":"2026-01-01T00:00:00","end_time":"2026-01-01T01:00:00Z"}`, 422},
		{"POST", "/v1/agent/execute-tool", `{"params":{}}`, 422},
		{"POST", "/v1/agent/execute-tool", `{"tool_name":"t","params":null}`, 422},
		{"GET", "/memory/search?limit=no", "", 422},
		{"GET", "/memory/search?limit=501", "", 400},
		{"GET", "/memory/search?offset=-1", "", 400},
		{"GET", "/memory/search?as_of=2026-01-01", "", 400},
		{"GET", "/memory/vector/search", "", 422},
		{"GET", "/memory/vector/search?query=a&limit=101", "", 400},
		{"GET", "/memory/archive/search?include_archive=invalid", "", 422},
		{"GET", "/memory/archive/search", "", 403},
		{"POST", "/v1/integrations/notification", "{}", 400},
	} {
		t.Run(tc.method+tc.path, func(t *testing.T) {
			w := httptest.NewRecorder()
			req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
			req.Header.Set("Authorization", apitest.Bearer("validation-owner"))
			kit.Handler().ServeHTTP(w, req)
			if w.Code != tc.status || !strings.Contains(w.Body.String(), "detail") {
				t.Fatalf("got %d %s", w.Code, w.Body.String())
			}
		})
	}
}

func TestInventory(t *testing.T) {
	seen := map[string]bool{}
	for _, path := range []string{"notification-settings", "mentor-notification-settings", "daily-summary-settings"} {
		for _, method := range []string{"GET", "PATCH"} {
			seen[method+" /v1/users/"+path] = true
		}
	}
	seen["POST /v1/users/fcm-token"] = true
	seen["PUT /v1/users/time-zone"] = true
	for _, r := range searchtools.Unit(searchtools.Ports{}).Routes {
		k := r.Method + " " + r.Pattern
		if seen[k] {
			t.Errorf("collision: %s", k)
		}
		seen[k] = true
	}
	if len(seen) != 25 {
		t.Fatal("expected 17 new routes and 8 existing routes")
	}
}
