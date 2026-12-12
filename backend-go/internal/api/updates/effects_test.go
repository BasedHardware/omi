package updates_test

import (
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMountReadOnlyAtomic(t *testing.T) {
	t.Parallel()
	u := (&world{}).unit(t)

	if len(u.Routes) != 12 {
		t.Fatalf("got %d routes, want 12", len(u.Routes))
	}
	cached := []string{
		"/v2/firmware/latest",
		"/v2/firmware/stable",
		"/v2/firmware/version",
		"/v2/desktop/appcast.xml",
		"/v2/desktop/download/latest",
		"/v2/desktop/download/beta",
		"/v2/desktop/update-feed/windows",
		"/v2/desktop/download/windows",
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
