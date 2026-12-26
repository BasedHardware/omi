package integrations_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/integrations"
)

func TestCalendarOnboardingStates(t *testing.T) {
	t.Parallel()
	cases := []struct {
		want                              string
		connected, skipped, reauth, token bool
	}{
		{want: "not_started"},
		{want: "skipped", skipped: true},
		{want: "connected", connected: true, token: true},
		{want: "needs_reconnect", connected: true},
		{want: "needs_reconnect", connected: true, token: true, reauth: true},
	}
	for _, c := range cases {
		got := integrations.CalendarOnboarding(c.connected, c.skipped, c.reauth, c.token, new("invalid_grant"))
		if got.State != c.want || got.Completed != (c.connected || c.skipped) ||
			got.NeedsReconnect != (c.want == "needs_reconnect") || (got.ReauthReason != nil) != c.reauth {
			t.Errorf("onboarding = %+v, want %s", got, c.want)
		}
	}
}
