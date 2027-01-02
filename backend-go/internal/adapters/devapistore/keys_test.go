package devapistore

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
)

// TestVoiceInboxMatchesPython pins voice_inbox_summary (backend/database/lead_agent.py).
func TestVoiceInboxMatchesPython(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 25, 12, 0, 0, 0, time.UTC)
	const url, secret = "https://agent.example.com/omi", "ciphertext"
	webhook := map[string]any{"mode": "webhook", "webhook_url": url, "webhook_secret": secret}
	seen := func(mode any, age time.Duration) map[string]any {
		return map[string]any{"mode": mode, "webhook_url": nil, "webhook_secret": nil, "last_seen_at": now.Add(-age)}
	}
	for _, trial := range []struct {
		name  string
		inbox any
		want  string
	}{
		{"webhook", webhook, `{"last_seen_at":null,"listening":true,"mode":"webhook","ready":true}`},
		{"webhook without a URL", map[string]any{"mode": "webhook", "webhook_secret": secret}, `{"last_seen_at":null,"listening":false,"mode":"webhook","ready":false}`},
		{"fresh long poll", seen("long_poll", 90*time.Second), `{"last_seen_at":"2026-12-25T11:58:30Z","listening":true,"mode":"long_poll","ready":true}`},
		{"stale long poll", seen("long_poll", 91*time.Second), `{"last_seen_at":"2026-12-25T11:58:29Z","listening":false,"mode":"long_poll","ready":true}`},
		{"long poll never seen", map[string]any{"mode": "long_poll"}, `{"last_seen_at":null,"listening":false,"mode":"long_poll","ready":false}`},
		{"seen without a mode", seen(nil, 0), `{"last_seen_at":"2026-12-25T12:00:00Z","listening":true,"mode":null,"ready":false}`},
		{"unknown mode", map[string]any{"mode": secret, "webhook_url": url}, `{"last_seen_at":null,"listening":false,"mode":null,"ready":false}`},
		{"empty", map[string]any{}, `null`},
		{"not a map", secret, `null`},
		{"absent", nil, `null`},
	} {
		t.Run(trial.name, func(t *testing.T) {
			t.Parallel()
			fields := developer.Document{"name": "Hermes", "voice_inbox": trial.inbox}
			got, err := json.Marshal(keyMetadata("key-1", fields, true, now)["voice_inbox"])
			if err != nil || string(got) != trial.want {
				t.Fatalf("voice_inbox = %s (%v), want %s", got, err, trial.want)
			}
		})
	}
	for _, mcp := range []bool{true, false} {
		item := keyMetadata("key-1", developer.Document{"voice_inbox": webhook}, mcp, now)
		body, err := json.Marshal(item)
		if err != nil || strings.Contains(string(body), "webhook_") || strings.Contains(string(body), url) || strings.Contains(string(body), secret) {
			t.Fatalf("mcp=%v leaks webhook details: %s (%v)", mcp, body, err)
		}
		if _, present := item["voice_inbox"]; present != mcp {
			t.Fatalf("mcp=%v: voice_inbox present = %v", mcp, present)
		}
	}
}
