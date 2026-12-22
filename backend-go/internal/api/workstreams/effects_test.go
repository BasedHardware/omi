package workstreams

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := Unit(Ports{
		Focus: struct{ FocusStore }{}, Attention: struct{ AttentionStore }{}, Events: struct{ EventStore }{},
		Checkpoints: struct{ CheckpointStore }{}, Artifacts: struct{ ArtifactStore }{},
		Workstreams: struct{ WorkstreamStore }{}, Association: struct{ AssociationIndex }{},
	}, clock.Fixed{})
	if len(u.Routes) != 15 {
		t.Fatalf("got %d routes, want 15", len(u.Routes))
	}
	kit := apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		want, activity, reason := apix.EffectMutation, apix.AuthReadOnly, "Policy.Effect"
		if r.Method == http.MethodGet && r.Pattern != "/v1/attention-items" {
			want, activity, reason = apix.EffectPureRead, apix.AuthWithActivityHooks, "read-only mounting requires AuthReadOnly"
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
}
