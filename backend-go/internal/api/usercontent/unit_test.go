package usercontent_test

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestSliceRoutes(t *testing.T) {
	t.Parallel()
	unit := usercontent.Unit(usercontent.Ports{Ratings: unusedPorts{}, Usage: unusedPorts{}, Recaps: unusedPorts{}, Profiles: unusedPorts{}, People: unusedPorts{}}, clock.Fixed{})
	if len(unit.Routes) != 15 {
		t.Fatalf("got %d routes", len(unit.Routes))
	}
	for _, route := range unit.Routes {
		if route.Method == http.MethodDelete {
			t.Fatalf("DELETE mounted for %s", route.Pattern)
		}
	}
	kit, err := apitest.Mount(unit, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/users/analytics/memory_summary?memory_id=m&value=1", http.NoBody)
	req.Header.Set("Authorization", "Bearer "+apitest.TestAdminKey+"uid-test")
	response := httptest.NewRecorder()
	kit.Handler().ServeHTTP(response, req)
	if response.Code != 200 {
		t.Fatalf("status %d: %s", response.Code, response.Body)
	}
}

type unusedPorts struct {
	usercontent.Ratings
	usercontent.UsageWriter
	recapPort
	usercontent.Profiles
	peoplePort
}

type recapPort = usercontent.Recaps
type peoplePort = usercontent.People
