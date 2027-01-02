package devtailstore

import (
	"net/http"
	"testing"
)

// Search never returns a recording with the pre-pairing mark.
func TestSearchLeavesAnEarlyRecordingOut(t *testing.T) {
	f := openFixture(t)
	now := f.s.Clock.Now()
	for id, marked := range map[string]bool{"early": true, "later": false} {
		f.seed(t, "conversations/"+id, doc{
			"id": id, "created_at": now, "started_at": now, "finished_at": now, "status": "completed", "discarded": false,
			"pre_pairing_quarantined": marked, "structured": doc{"title": id},
		})
	}
	f.results = Results{Keyword: true, Hits: []Hit{{ID: "early"}, {ID: "later"}}}
	rows, ok := f.request(t, http.MethodGet, conversations+"/search?query=x", "", 200)["conversations"].([]any)
	if !ok || len(rows) != 1 {
		t.Fatal(rows)
	}
	if row, ok := rows[0].(doc); !ok || row["id"] != "later" {
		t.Fatal(rows)
	}
}

// Neither an edit nor a deletion through the Developer API finds such a recording.
func TestAnEarlyRecordingIsNotThere(t *testing.T) {
	f := openFixture(t)
	for _, mark := range []doc{{"pre_pairing_quarantined": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		mark["created_at"], mark["is_locked"] = f.s.Clock.Now(), true
		f.seed(t, "conversations/c", mark)
		f.request(t, http.MethodPatch, conversations+"/c", `{"title":"new"}`, 404)
		f.request(t, remove, conversations+"/c", "", 404)
		if row := f.get(t, "users/"+owner+"/conversations/c"); row["is_locked"] != true || row["structured"] != nil {
			t.Fatal(row)
		}
	}
	if f.b.Exists(t, "users/"+owner+"/deleted_conversations/c") {
		t.Fatal("deleted")
	}
}

// A task with the mark is answered as one that does not exist.
func TestATaskWithTheMarkIsNotThere(t *testing.T) {
	f := openFixture(t)
	for _, mark := range []doc{{"pre_pairing_quarantined": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		mark["description"], mark["created_at"], mark["completed"] = "old", f.s.Clock.Now(), false
		f.seed(t, "action_items/t", mark)
		f.request(t, http.MethodPatch, "/v1/dev/user/action-items/t", `{"description":"new"}`, 404)
		f.request(t, remove, "/v1/dev/user/action-items/t", "", 404)
		if row := f.get(t, "users/"+owner+"/action_items/t"); row["description"] != "old" {
			t.Fatal(row)
		}
	}
}

// A withdrawn conversation is neither found by search nor open to an edit.
func TestAWithdrawnConversationIsNotThere(t *testing.T) {
	f := openFixture(t)
	now := f.s.Clock.Now()
	for id, value := range map[string]any{"flag": true, "stamp": now, "unset": false} {
		f.seed(t, "conversations/"+id, doc{
			"id": id, "created_at": now, "started_at": now, "finished_at": now, "status": "completed", "discarded": false,
			"v3_owner_deleted": value, "structured": doc{"title": id},
		})
	}
	f.results = Results{Keyword: true, Hits: []Hit{{ID: "flag"}, {ID: "stamp"}, {ID: "unset"}}}
	rows, ok := f.request(t, http.MethodGet, conversations+"/search?query=x", "", 200)["conversations"].([]any)
	if !ok || len(rows) != 1 {
		t.Fatal(rows)
	}
	if row, ok := rows[0].(doc); !ok || row["id"] != "unset" {
		t.Fatal(rows)
	}
	for id, status := range map[string]int{"flag": 404, "stamp": 404, "unset": 200} {
		f.request(t, http.MethodPatch, conversations+"/"+id, `{"title":"new"}`, status)
	}
}
