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
		if r.Method == http.MethodGet && r.Pattern != "/v1/users/ai-profile" && r.Pattern != "/v1/users/developer/webhooks/status" {
			want := apix.EffectPureRead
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
	if err := kit.Server.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}
