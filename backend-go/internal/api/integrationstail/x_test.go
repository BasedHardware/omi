package integrationstail

import "testing"

func TestCallbackErrorTarget(t *testing.T) {
	for _, tc := range []struct {
		request callback
		want    string
	}{
		{callback{problem: "provider_detail", code: "code", state: "state"}, "omi://x/callback?error=access_denied"},
		{callback{problem: "provider_detail"}, "omi://x/callback?error=access_denied"},
		{callback{}, "omi://x/callback?error=missing_code"},
	} {
		got := Ports{}.callbackPage(t.Context(), nil, tc.request)
		if got.target != tc.want {
			t.Errorf("callbackPage(%+v) target = %q, want %q", tc.request, got.target, tc.want)
		}
	}
}
