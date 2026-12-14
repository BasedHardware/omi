package appscatalog_test

import (
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMountReadOnlyAtomic(t *testing.T) {
	t.Parallel()
	u := appscatalog.Unit(appscatalog.Ports{})

	if len(u.Routes) != 15 {
		t.Fatalf("got %d routes, want 15", len(u.Routes))
	}
	cached := []string{
		"/v1/apps",
		"/v2/apps",
		"/v2/apps/capability/{capability_id}/grouped",
		"/v2/apps/search",
		"/v1/approved-apps",
		"/v1/apps/popular",
		"/v1/apps/{app_id}",
	}
	approve := func(method, pattern string) bool { return method == "GET" && slices.Contains(cached, pattern) }
	for _, r := range u.Routes {
		want := apix.EffectPureRead
		if approve(r.Method, r.Pattern) {
			want = apix.EffectReadWithCache
		}
		if r.Policy.Effect != want {
			t.Fatalf("%s %s: effect %v, want %v", r.Method, r.Pattern, r.Policy.Effect, want)
		}
	}

	// Open needs an initial route. Keep the unit under test entirely off the server.
	seed := u.Routes[0]
	seed.Pattern = "/mount-test-seed"
	server := apitest.Open(t, apix.Unit{Name: "seed", Routes: []apix.Route{seed}, Reasons: u.Reasons}, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Server
	if err := server.MountReadOnly(u, nil); err == nil {
		t.Fatal("mounted without cache approval")
	}
	bad := u
	bad.Routes = slices.Clone(u.Routes)
	last := &bad.Routes[len(bad.Routes)-1]
	for _, effect := range []apix.Effect{apix.EffectUnclassified, apix.EffectMutation} {
		last.Policy.Effect = effect
		if err := server.MountReadOnly(bad, approve); err == nil || !strings.Contains(err.Error(), last.Method+" "+last.Pattern) {
			t.Fatalf("effect %v: %v", effect, err)
		}
	}
	// A partial registration above would collide with this retry.
	if err := server.MountReadOnly(u, approve); err != nil {
		t.Fatal(err)
	}
	u.Name = "duplicate"
	errDup := server.MountReadOnly(u, approve)
	for _, r := range u.Routes {
		if errDup == nil || !strings.Contains(errDup.Error(), r.Method+" "+r.Pattern+": this method and pattern is already mounted") {
			t.Errorf("%s %s was not registered", r.Method, r.Pattern)
		}
	}
}
