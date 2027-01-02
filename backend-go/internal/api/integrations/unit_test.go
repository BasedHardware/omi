package integrations

import (
	"maps"
	"net/http"
	"slices"
	"strings"
	"testing"
	"time"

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

func TestAppReadsDeclarePythonsRateLimits(t *testing.T) {
	t.Parallel()
	want := map[string]int{
		"/v2/integrations/{app_id}/memories":             120,
		"/v2/integrations/{app_id}/conversations":        60,
		"/v2/integrations/{app_id}/search/conversations": 60,
		"/v2/integrations/{app_id}/tasks":                120,
	}
	got := map[string]int{}
	for _, route := range Unit(Handlers{}).Routes {
		limit := route.Policy.RateLimit
		if !strings.HasPrefix(route.Pattern, "/v2/") {
			continue
		}
		if limit.Window != time.Hour || limit.Outage != apix.OutageRefuse || limit.Subject != apix.SubjectCustom {
			t.Errorf("%s limit = %+v", route.Pattern, limit)
		}
		got[route.Pattern] = limit.Max
	}
	if !maps.Equal(got, want) {
		t.Fatalf("read limits = %v, want %v", got, want)
	}
}

func TestMountReadOnlyRejectsFirstPartyActivity(t *testing.T) {
	t.Parallel()
	unit := Unit(Handlers{})
	err := new(apix.Server).MountReadOnly(unit, func(string, string) bool { return true })
	if err == nil {
		t.Fatal("read-only mount accepted routes with implicit writes")
	}
	for _, route := range unit.Routes {
		wantActivity := apix.AuthReadOnly
		want := apix.EffectPureRead
		if route.Pattern == "/v1/messaging/links" {
			want = apix.EffectReadWithCache
		}
		if strings.HasPrefix(route.Pattern, "/v1/") {
			wantActivity = apix.AuthWithActivityHooks
			if !strings.Contains(err.Error(), route.Method+" "+route.Pattern+": read-only mounting requires AuthReadOnly") {
				t.Errorf("missing rejection for %s in %v", route.Pattern, err)
			}
		}
		if route.Policy.AuthActivity != wantActivity {
			t.Errorf("%s activity = %v, want %v", route.Pattern, route.Policy.AuthActivity, wantActivity)
		}
		if route.Policy.Effect != want {
			t.Errorf("%s effect = %v, want %v", route.Pattern, route.Policy.Effect, want)
		}
	}
}
