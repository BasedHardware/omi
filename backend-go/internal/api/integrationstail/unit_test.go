package integrationstail_test

import (
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestRouteDifference(t *testing.T) {
	t.Parallel()
	u := integrationstail.Unit(integrationstail.Ports{})
	want := []string{
		"POST /v1/calendar/meetings",
		"POST /v1/calendar/meetings/reconcile",
		"POST /v1/calendar/onboarding/skip",
		"POST /v1/calendar/onboarding/reset",
		"GET /v1/calendar/google/calendars",
		"PUT /v1/calendar/google/calendars",
		"GET /v1/calendar/google/events",
		"GET /v1/calendar/capture-gaps",
		"POST /v1/import/limitless",
		"POST /v1/import/transcripts",
		"POST /v1/import/jobs/{job_id}/cancel",
		"DELETE /v1/import/jobs/{job_id}",
		"DELETE /v1/import/limitless/conversations",
		"POST /v1/messaging/link-proofs",
		"DELETE /v1/messaging/links/{link_id}",
		"PATCH /v1/messaging/links/{link_id}",
		"POST /v1/messaging/webhooks/{adapter_id}",
		"GET /v1/x/oauth-url",
		"GET /v1/x/oauth/callback",
		"POST /v1/x/sync",
		"POST /v1/x/disconnect",
	}
	var got []string
	for _, r := range u.Routes {
		got = append(got, r.Method+" "+r.Pattern)
	}
	slices.Sort(want)
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("unexpected routes %v", got)
	}
	apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
}

func TestCalendarOnboarding(t *testing.T) {
	u := integrationstail.CalendarOnboarding(nil, nil)
	if u.Name != "calendar-onboarding" || len(u.Routes) != 2 {
		t.Fatal("unexpected onboarding unit")
	}
	for _, r := range u.Routes {
		p := r.Policy
		if r.Method != http.MethodPost || p.Effect != apix.EffectMutation || p.Deletion != apix.GateEnforced ||
			p.AuthActivity != apix.AuthWithActivityHooks || p.MaxBodyBytes != apix.BodyNone {
			t.Errorf("unexpected policy for %s", r.Pattern)
		}
	}
}
