package userdatawrite

import (
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestShell(t *testing.T) {
	kit, err := apitest.Mount(Unit(nil), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct{ method, path, body string }{
		{"DELETE", "/v3/memories/batch", `{"memory_ids":null}`},
		{"PATCH", "/v3/memories/m/read", `{}`},
		{"POST", "/v3/memories/m/review", ""},
	} {
		r := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
		r.Header.Set("Authorization", apitest.Bearer("uid-test-1"))
		r.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		if w.Code != 422 {
			t.Fatalf("%s status %d %s", tc.path, w.Code, w.Body.String())
		}
	}
}
