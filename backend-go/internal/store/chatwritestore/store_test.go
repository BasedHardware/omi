package chatwritestore

import (
	"testing"
	"time"
)

func TestSessionView(t *testing.T) {
	now := time.Unix(1, 0)
	view := sessionView("id", Fields{"plugin_id": "app", "shaped_context": "private"}, now)
	if view["app_id"] != "app" || view["title"] != "New Chat" || view["shaped_context"] != nil || view["created_at"] != now {
		t.Fatal(view)
	}
}
