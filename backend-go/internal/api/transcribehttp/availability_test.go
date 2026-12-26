package transcribehttp

import (
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// The subset mounts read-only, matches its declaration route for route and
// answers Python's constant body: 200 for a user, 401 without credentials.
func TestAvailabilitySubset(t *testing.T) {
	t.Parallel()
	u, err := AvailabilityUnit()
	if err != nil {
		t.Fatal(err)
	}
	d := AvailabilityDeclaration()
	if d.Name != AvailabilityName || u.Name != d.Name || len(u.Routes) != 1 || len(d.Routes) != 1 {
		t.Fatalf("unit %+v, declaration %+v", u, d)
	}
	r, want := u.Routes[0], d.Routes[0]
	if r.Method != want.Method || r.Pattern != want.Pattern || r.Policy.Effect != apix.EffectPureRead ||
		r.Policy.Effect != want.Policy.Effect || r.Policy.AuthActivity != apix.AuthReadOnly || want.Policy.AuthActivity != apix.AuthReadOnly {
		t.Fatalf("route %+v, declared %+v", r, want)
	}
	apitest.CheckPolicies(t, u)
	h := apitest.Handler(u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, c := range []struct {
		auth, body string
		status     int
	}{
		{"Bearer " + apitest.TestAdminKey + "uid-test-1", `{"available":true}`, 200},
		{"", "", 401},
	} {
		req := httptest.NewRequestWithContext(t.Context(), "GET", "/v3/speech-profile/stt-availability", nil)
		if c.auth != "" {
			req.Header.Set("Authorization", c.auth)
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		if w.Code != c.status || (c.body != "" && w.Body.String() != c.body) {
			t.Errorf("authenticated=%v: %d %s", c.auth != "", w.Code, w.Body)
		}
	}
}
