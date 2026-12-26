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
	kit := apitest.Open(t, writes, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, r := range writes.Routes {
		key := r.Method + " " + r.Pattern
		want, activity, reason := apix.EffectMutation, apix.AuthReadOnly, "Policy.Effect"
		if r.Method == http.MethodGet && r.Pattern != "/v1/frame-requests/pending" && r.Pattern != "/v1/conversations/{conversation_id}/screenshots" {
			want, activity, reason = apix.EffectPureRead, apix.AuthWithActivityHooks, "read-only mounting requires AuthReadOnly"
		}
		if strings.Contains(r.Pattern, "/screenshot") || r.Pattern == "/v1/screen-frame-egress/settings" {
			activity, reason = apix.AuthWithActivityHooks, "read-only mounting requires AuthReadOnly"
		}
		if r.Policy.Effect != want || r.Policy.AuthActivity != activity {
			t.Errorf("%s: effect/activity = %v/%v, want %v/%v", key, r.Policy.Effect, r.Policy.AuthActivity, want, activity)
		}
		single := u
		single.Routes = []apix.Route{r}
		err := kit.Server.MountReadOnly(single, func(string, string) bool { return true })
		if err == nil || !strings.Contains(err.Error(), key+": "+reason) {
			t.Errorf("%s: expected read-only rejection, got %v", key, err)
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
