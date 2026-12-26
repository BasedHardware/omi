package pipelinehttpstore

import "testing"

// The list of conversations with tasks leaves out a recording with the pre-pairing mark.
func TestTaskPageLeavesAnEarlyRecordingOut(t *testing.T) {
	f := open(t)
	now := f.store.Clock.Now()
	f.put(t, "users/u/conversations/c", row{
		"created_at": now, "started_at": now, "finished_at": now, "status": "completed",
		"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture", "structured": row{"title": "private", "overview": "private"},
	})
	f.put(t, "users/u/action_items/a", row{"conversation_id": "c"})
	f.put(t, "users/u/conversations/d", row{"created_at": now, "started_at": now, "status": "completed", "structured": row{"title": "ordinary"}})
	f.put(t, "users/u/action_items/b", row{"conversation_id": "d"})
	items, ok := f.request(t, user+"with-tasks/page", row{}, 200)["items"].([]row)
	if !ok || len(items) != 1 || items[0]["id"] != "d" {
		t.Fatal(items)
	}
}
