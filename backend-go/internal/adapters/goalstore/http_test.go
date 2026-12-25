package goalstore

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestGoalHTTPCompatibility(t *testing.T) {
	t.Parallel()
	b, s, _ := fixture(t)
	unit, err := goals.Unit(s)
	if err != nil {
		t.Fatal(err)
	}
	if len(unit.Routes) != 18 {
		t.Fatalf("got %d routes, want 18", len(unit.Routes))
	}
	kit, err := apitest.Mount(unit, apitest.Deps{Gate: emulatorGate{b.Store}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	request := func(method, path, body, uid string) *httptest.ResponseRecorder {
		req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
		req.Header.Set("Authorization", apitest.Bearer(uid))
		req.Header.Set("Content-Type", "application/json")
		res := httptest.NewRecorder()
		kit.Handler().ServeHTTP(res, req)
		return res
	}
	if got := request(http.MethodGet, "/v1/goals", "", "uid-test-1"); got.Code != 200 || strings.TrimSpace(got.Body.String()) != "null" {
		t.Fatalf("current = %d %s", got.Code, got.Body)
	}
	got := request(http.MethodPost, "/v1/goals", `{"title":"Walk","description":"Outside"}`, "uid-test-1")
	if got.Code != 200 || !strings.Contains(got.Body.String(), `"desired_outcome":"Outside"`) ||
		!strings.Contains(got.Body.String(), `"goal_type":"scale"`) {
		t.Fatalf("create = %d %s", got.Code, got.Body)
	}
	if got := request(http.MethodGet, "/v1/goals/goal_001122334455", "", "uid-test-2"); got.Code != 404 {
		t.Fatalf("other owner's read = %d %s", got.Code, got.Body)
	}
}

type emulatorGate struct{ docs *docstore.Store }

// Status reads the emulator marker without a startup-sensitive test timeout.
func (g emulatorGate) Status(ctx context.Context, owner string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, owner)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}
