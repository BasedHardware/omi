package pilot

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := Unit(&activityRecorder{})
	if len(u.Routes) != 2 {
		t.Fatalf("got %d routes, want 2", len(u.Routes))
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, r := range u.Routes {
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
}

type activityRecorder struct {
	device Device
	owner  string
}

func (a *activityRecorder) RegisterDevice(_ context.Context, call apix.Call, d Device) error {
	a.device, a.owner = d, call.Tenant()
	return nil
}

func (a *activityRecorder) ListMemories(context.Context, apix.Call, ListRequest) ([]Memory, error) {
	return nil, nil
}

func TestFixtureRecordsActivityBeforeValidation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		method, path, body string
		status             int
	}{
		{http.MethodGet, "/v3/memories", "", 200},
		{http.MethodGet, "/v3/memories?limit=bad", "", 422},
		{http.MethodPost, "/v3/memories", "{}", 422},
	} {
		store := &activityRecorder{}
		kit := apitest.Open(t, Unit(store), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
		req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
		req.Header.Set("Authorization", apitest.Bearer("fixture-owner"))
		req.Header.Set("X-App-Platform", "ios")
		req.Header.Set("X-Device-Id-Hash", "12345678")
		res := httptest.NewRecorder()
		kit.Handler().ServeHTTP(res, req)
		if res.Code != tc.status || store.owner != "fixture-owner" || store.device.ClientDeviceID() != "ios_12345678" {
			t.Errorf("%s %s: got %d, activity %+v", tc.method, tc.path, res.Code, store)
		}
	}
}
