package screenframes

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := Unit(Ports{})
	if len(u.Routes) != 17 {
		t.Fatalf("got %d routes, want 17", len(u.Routes))
	}
	writes, reads := u, u
	writes.Name += "-writes"
	writes.Routes, reads.Routes = nil, nil
	for _, r := range u.Routes {
		if r.Method == http.MethodGet && r.Pattern == "/v1/conversations/{conversation_id}/shared/screenshots" {
			want := apix.EffectReadWithCache
			if r.Policy.Effect != want {
				t.Errorf("%s: effect %d, want %d", r.Pattern, r.Policy.Effect, want)
			}
			reads.Routes = append(reads.Routes, r)
		} else {
			writes.Routes = append(writes.Routes, r)
		}
	}
	kit := apitest.Open(t, writes, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, r := range writes.Routes {
		key := r.Method + " " + r.Pattern
		if r.Policy.Effect != apix.EffectMutation {
			t.Errorf("%s: effect %d, want mutation", key, r.Policy.Effect)
		}
		single := u
		single.Routes = []apix.Route{r}
		err := kit.Server.MountReadOnly(single, func(string, string) bool { return true })
		if err == nil || !strings.Contains(err.Error(), key+": Policy.Effect") {
			t.Errorf("%s: expected effect rejection, got %v", key, err)
		}
	}
	if err := kit.Server.MountReadOnly(reads, nil); err == nil || !strings.Contains(err.Error(), "GET /v1/conversations/{conversation_id}/shared/screenshots: Policy.Effect") {
		t.Fatalf("unapproved owner cache: %v", err)
	}
	if err := kit.Server.MountReadOnly(reads, func(method, path string) bool {
		return method == http.MethodGet && path == "/v1/conversations/{conversation_id}/shared/screenshots"
	}); err != nil {
		t.Fatal(err)
	}
}
