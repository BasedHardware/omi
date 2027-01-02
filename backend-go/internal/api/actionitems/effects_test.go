package actionitems

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := apix.Unit{Name: "action-items", Reasons: Reasons(), Routes: unit{}.routes()}
	if len(u.Routes) != 18 {
		t.Fatalf("got %d routes, want 18", len(u.Routes))
	}
	writes, reads := u, u
	writes.Name += "-writes"
	writes.Routes, reads.Routes = nil, nil
	for _, r := range u.Routes {
		if r.Method == http.MethodGet && r.Pattern == "/v1/action-items/shared/{token}" {
			want := apix.EffectPureRead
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
		if r.Pattern == "/v1/action-items/pending-sync" {
			activity, reason = apix.AuthWithActivityHooks, "read-only mounting requires AuthReadOnly"
		} else if r.Method == http.MethodGet {
			want, activity, reason = apix.EffectPureRead, apix.AuthWithActivityHooks, "read-only mounting requires AuthReadOnly"
			if r.Pattern == "/v1/action-items" {
				want = apix.EffectReadWithCache
			}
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
	if err := kit.Server.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}
