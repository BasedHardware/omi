package pipelinehttpstore

import (
	"errors"
	"reflect"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
)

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

// A change to such a recording is answered as for one that is not there, also when an earlier answer is stored.
func TestAnEarlyRecordingIsNotChanged(t *testing.T) {
	f := open(t)
	const path = "users/u/conversations/c"
	for _, mark := range []row{{"pre_pairing_quarantined": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}, {"deleted": true}} {
		m := pipelinehttp.Mutation{ID: "one", ConversationID: "c", Operation: row{"type": "set_title", "title": "new"}}
		m.Base = f.put(t, path, row{"structured": row{"title": "private"}})
		if _, err := f.store.Mutate(t.Context(), tenant(t), m); err != nil {
			t.Fatal(err)
		}
		mark["structured"], mark["is_locked"] = row{"title": "private"}, true
		current := f.put(t, path, mark)
		again, stale, exact := m, m, m
		stale.ID, exact.ID, exact.Base = "two", "three", current
		for _, m := range []pipelinehttp.Mutation{again, stale, exact} {
			if out, err := f.store.Mutate(t.Context(), tenant(t), m); !errors.Is(err, pipelinehttp.ErrMissing) || out != nil {
				t.Errorf("%v %s: %v %v", mark, m.ID, out, err)
			}
		}
		doc, err := f.db.Raw.Doc(path).Get(t.Context())
		if err != nil || !reflect.DeepEqual(doc.Data(), map[string]any(mark)) {
			t.Errorf("changed: %v %v", doc.Data(), err)
		}
	}
}

func TestTaskPresenceLeavesAnEarlyRecordingOut(t *testing.T) {
	f := open(t)
	for id, data := range map[string]row{"c": {"status": "completed"}, "flag": {"pre_pairing_quarantined": true},
		"reason": {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		f.put(t, "users/u/conversations/"+id, data)
		f.put(t, "users/u/action_items/"+id, row{"conversation_id": id})
	}
	out := f.request(t, user+"task-presence", row{"conversation_ids": []string{"c", "flag", "reason"}}, 200)
	if want := map[string]bool{"c": true, "flag": false, "reason": false}; !reflect.DeepEqual(out["presence"], want) {
		t.Fatal(out)
	}
}
