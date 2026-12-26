package main

import "testing"

func TestDesktopChatRoute(t *testing.T) {
	for _, r := range []struct{ mode, pin, allow, dispatch, want string }{
		{"", "", "", "", "direct"},
		{"gateway", "", "", "", ""},
		{"gateway", "", "true", "", "gateway"},
		{"gateway", "luna", "yes", "", "gateway"},
		{" gateway ", " ON ", "1", "", "gateway"},
		{"gateway", "direct", "yes", "", "direct"},
		{"gateway", "off", "yes", "true", ""},
		{"gateway", "other", "true", "", ""},
		{"", "gateway", "true", "", ""},
	} {
		t.Setenv("OMI_LLM_GATEWAY_FEATURE_MODE", r.mode)
		t.Setenv("OMI_LLM_CHAT_AGENT_ROUTE", r.pin)
		t.Setenv("OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE", r.allow)
		t.Setenv("STT_CAP_DISPATCH_ENFORCEMENT", r.dispatch)
		if got := desktopChatRoute(); got != r.want {
			t.Errorf("%+v got %q", r, got)
		}
	}
}
