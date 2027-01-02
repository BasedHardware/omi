package integrationstail

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// OnboardingStore updates only the caller's Google Calendar prompt state.
type OnboardingStore interface {
	Onboard(context.Context, apix.Call, bool, time.Time) error
}

// CalendarOnboarding exposes the two local writes without enabling Google API calls.
func CalendarOnboarding(store OnboardingStore, clk clock.Clock) apix.Unit {
	routes := onboardingRoutes(store, clk)
	for i := range routes {
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "calendar-onboarding", Reasons: Reasons(), Routes: routes}
}

func onboardingRoutes(store OnboardingStore, clk clock.Clock) []apix.Route {
	write := func(action, key string, skip bool) apix.Route {
		h := apix.NoInputJSON(func(ctx context.Context, c apix.Call) (result, error) {
			if err := store.Onboard(ctx, c, skip, clk.Now().UTC()); err != nil {
				return nil, err
			}
			return result{key: true}, nil
		})
		return route("POST", "/v1/calendar/onboarding/"+action, apix.BodyNone, h)
	}
	return []apix.Route{write("skip", "skipped", true), write("reset", "reset", false)}
}
