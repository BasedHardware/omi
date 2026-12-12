package integrations

import (
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestSlice1aSurface(t *testing.T) {
	t.Parallel()
	want := []string{
		"GET /v1/calendar/meetings",
		"GET /v1/calendar/meetings/{meeting_id}",
		"GET /v1/calendar/onboarding/status",
		"GET /v1/import/jobs",
		"GET /v1/import/jobs/{job_id}",
		"GET /v1/integrations/{app_key}",
		"GET /v1/messaging/links",
		"GET /v1/x/connection-status",
		"GET /v1/x/posts",
		"GET /v2/integrations/{app_id}/conversations",
		"GET /v2/integrations/{app_id}/memories",
		"GET /v2/integrations/{app_id}/tasks",
		"POST /v2/integrations/{app_id}/search/conversations",
	}
	routes := Unit(Handlers{}).Routes
	got := make([]string, 0, len(routes))
	for _, route := range routes {
		if route.Policy.Deletion != apix.GateEnforced {
			t.Errorf("%s must enforce the deletion gate", route.Pattern)
		}
		wantBody := apix.BodyNone
		if route.Method == http.MethodPost {
			wantBody = 64 << 10
		}
		if route.Policy.MaxBodyBytes != wantBody {
			t.Errorf("%s body limit = %d, want %d", route.Pattern, route.Policy.MaxBodyBytes, wantBody)
		}
		got = append(got, route.Method+" "+route.Pattern)
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("Slice 1a routes = %v, want %v", got, want)
	}
}
