package main

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
)

func TestDesktopGeminiConfiguration(t *testing.T) {
	checks := map[string]string{"STT_CAP_DISPATCH_ENFORCEMENT": "true", "LADDER_V1_PRO_GATES_ENABLED": "true", "LADDER_V1_RETIRE_PRO_ALIAS_ENABLED": "true", "LADDER_V1_PLUS_MONTH_PRICE_ID": "synthetic", "OMI_VERTEX_RESERVATION_STATES": "{}", "CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED": "false"}
	for key := range checks {
		t.Setenv(key, "")
	}
	for _, pin := range []string{chatextras.Flash, chatextras.Flash38} {
		if !pinnedDesktopProxy(pin) {
			t.Fatalf("pinned order %s rejected", pin)
		}
	}
	for _, pin := range []string{"", "other"} {
		if pinnedDesktopProxy(pin) {
			t.Fatalf("invalid pin %q", pin)
		}
	}
	for key, v := range checks {
		t.Setenv(key, v)
		if pinnedDesktopProxy(chatextras.Flash) {
			t.Errorf("admitted unsupported %s", key)
		}
		t.Setenv(key, "")
	}
}
