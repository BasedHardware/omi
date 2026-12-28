package usercontent_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestReadOnlyEffects(t *testing.T) {
	t.Parallel()
	p := unusedPorts{}
	u := usercontent.Unit(usercontent.Ports{Ratings: p, Usage: p, Recaps: p, Profiles: p, People: p}, clock.Fixed{})
	b := usercontent.SliceBUnit(&stagedPorts{}, &stagedPorts{})
	u.Routes = append(u.Routes, b.Routes...)
	if len(u.Routes) != 23 {
		t.Fatalf("got %d routes, want 23", len(u.Routes))
	}
	writes, reads := u, u
	writes.Name += "-writes"
	writes.Routes, reads.Routes = nil, nil
	for _, r := range u.Routes {
		if r.Method == http.MethodGet && r.Pattern == "/v1/daily-summaries/{summary_id}/shared" {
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
		if r.Method == http.MethodGet && r.Pattern != "/v1/users/ai-profile" && r.Pattern != "/v1/users/developer/webhooks/status" {
			want, activity, reason = apix.EffectPureRead, apix.AuthWithActivityHooks, "read-only mounting requires AuthReadOnly"
			if r.Pattern == "/v1/users/people" || r.Pattern == "/v1/users/people/{person_id}" {
				want = apix.EffectReadWithCache
			}
		}
		switch key {
		case "POST /v1/users/desktop-usage/daily", "POST /v1/users/people", "PATCH /v1/users/people/{person_id}/name",
			"PATCH /v1/users/daily-summaries/{summary_id}/visibility", "DELETE /v1/users/daily-summaries/{summary_id}":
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
	if err := kit.Server.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}
