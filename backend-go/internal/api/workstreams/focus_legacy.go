package workstreams

import (
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"
)

// NormalizeFocus projects stored rows using the legacy focus-session defaults.
func NormalizeFocus(id string, fields map[string]any) FocusSession {
	session := FocusSession{
		ID: id, Status: strings.TrimSpace(pythonString(fields["status"])),
		App: strings.TrimSpace(pythonString(fields["app_or_site"])), Description: pythonString(fields["description"]),
		CreatedAt: time.Unix(0, 0).UTC(),
	}
	if session.Status == "" {
		session.Status = "focused"
	}
	if session.App == "" {
		session.App = "Unknown"
	}
	if raw := fields["message"]; raw != nil {
		message := pythonString(raw)
		session.Message = &message
	}
	switch value := fields["created_at"].(type) {
	case time.Time:
		session.CreatedAt = value
	case string:
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05", dayFormat} {
			if parsed, err := time.Parse(layout, strings.TrimSpace(value)); err == nil {
				session.CreatedAt = parsed
				break
			}
		}
	}
	if seconds, err := strconv.ParseFloat(strings.TrimSpace(pythonString(fields["duration_seconds"])), 64); err == nil && !math.IsNaN(seconds) && seconds < float64(math.MaxInt) {
		duration := int(max(0, seconds))
		session.Duration = &duration
	}
	return session
}

func pythonString(value any) string {
	switch value := value.(type) {
	case nil:
		return ""
	case bool:
		if value {
			return "True"
		}
		return "False"
	default:
		return fmt.Sprint(value)
	}
}
