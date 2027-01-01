// Package webhookkeys describes the Python developer webhook Redis contract.
package webhookkeys

// Kind is the value of models.users.WebhookType.
type Kind string

// Developer webhook kinds from backend/models/users.py.
const (
	AudioBytes          Kind = "audio_bytes"
	AudioBytesWebsocket Kind = "audio_bytes_websocket"
	RealtimeTranscript  Kind = "realtime_transcript"
	MemoryCreated       Kind = "memory_created"
	DaySummary          Kind = "day_summary"
	ButtonEvent         Kind = "button_event"
)

// StatusKey and SettingKey match redis_db.py when passed a raw wire string.
func StatusKey(uid string, kind Kind) string {
	return "users:" + uid + ":developer:webhook_status:" + string(kind)
}

// SettingKey addresses the raw wire string setting.
func SettingKey(uid string, kind Kind) string {
	return "users:" + uid + ":developer:webhook:" + string(kind)
}

// EnumStatusKey and EnumSettingKey match the WebhookType arguments used by
// routers/users.py and utils/webhooks.py. Python 3.11+ f-strings use Enum.__str__
// here, whereas webhook_health.py explicitly extracts .value.
func EnumStatusKey(uid string, kind Kind) string {
	return StatusKey(uid, "WebhookType."+kind)
}

// EnumSettingKey addresses the setting written with a Python enum argument.
func EnumSettingKey(uid string, kind Kind) string {
	return SettingKey(uid, "WebhookType."+kind)
}

// HealthKey addresses the per-kind delivery health hash.
func HealthKey(uid string, kind Kind) string {
	return "dev_webhook_health:" + uid + ":" + string(kind)
}

// DLQKey addresses the shared list of failed deliveries for a user.
func DLQKey(uid string) string {
	if uid == "" {
		uid = "unknown"
	}
	return "dev_webhook_dlq:" + uid
}

// Enabled and Disabled are the exact status strings written by redis_db.py.
const (
	Enabled  = "true"
	Disabled = "false"
)

// ParseStatus preserves the missing state used for first-time setup.
// Inputs are decoded Redis strings and the GET presence flag.
func ParseStatus(value string, found bool) (enabled, present bool) {
	return found && value == Enabled, found
}
