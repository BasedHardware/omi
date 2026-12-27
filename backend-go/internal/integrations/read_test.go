package integrations_test

import (
	"strings"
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
		{want: "needs_reconnect", reauth: true},
		{want: "needs_reconnect", connected: true, reauth: true},
		{want: "connected", connected: true, token: true, reauth: true},
	}
	for _, c := range cases {
		got := integrations.CalendarOnboarding(c.connected, c.skipped, c.reauth, c.token, new("invalid_grant"))
		if got.State != c.want || got.Completed != (c.connected || c.skipped) ||
			got.NeedsReconnect != (c.want == "needs_reconnect") || (got.ReauthReason != nil) != (c.reauth && got.NeedsReconnect) {
			t.Errorf("onboarding = %+v, want %s", got, c.want)
		}
	}
}

func TestLockedPreviewKeepsCompleteCodePoints(t *testing.T) {
	t.Parallel()
	short := strings.Repeat("界", 70)
	if result := integrations.Preview(short); result != short {
		t.Errorf("exact-length preview = %q", result)
	}
	if result := integrations.Preview(short + "界"); result != short+"..." {
		t.Errorf("truncated preview = %q", result)
	}
}
