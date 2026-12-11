package webhookkeys

import "testing"

func TestPythonWebhookTypeKeys(t *testing.T) {
	for _, hook := range []string{"audio_bytes", "realtime_transcript"} {
		if got, want := Status("owner", hook), "users:owner:developer:webhook_status:WebhookType."+hook; got != want {
			t.Errorf("Status(%q): %q, want %q", hook, got, want)
		}
		if got, want := Setting("owner", hook), "users:owner:developer:webhook:WebhookType."+hook; got != want {
			t.Errorf("Setting(%q): %q, want %q", hook, got, want)
		}
	}
}
