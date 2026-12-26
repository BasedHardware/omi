package integrations

import (
	"slices"
	"strings"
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
	}
	routes := UserUnit(Handlers{}).Routes
	got := make([]string, 0, len(routes))
	for _, route := range routes {
		if route.Policy.Deletion != apix.GateEnforced {
			t.Errorf("%s must enforce the deletion gate", route.Pattern)
		}
		if route.Policy.MaxBodyBytes != apix.BodyNone {
			t.Errorf("%s body limit = %d, want %d", route.Pattern, route.Policy.MaxBodyBytes, apix.BodyNone)
		}
		got = append(got, route.Method+" "+route.Pattern)
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("Slice 1a routes = %v, want %v", got, want)
	}
}

func TestMountReadOnlyRejectsFirstPartyActivity(t *testing.T) {
	t.Parallel()
	unit := UserUnit(Handlers{})
	err := new(apix.Server).MountReadOnly(unit, func(string, string) bool { return true })
	if err == nil {
		t.Fatal("read-only mount accepted routes with implicit writes")
	}
	for _, route := range unit.Routes {
		wantActivity := apix.AuthReadOnly
		want := apix.EffectPureRead
		if strings.HasPrefix(route.Pattern, "/v1/import/jobs") {
			want = apix.EffectMutation
		}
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
