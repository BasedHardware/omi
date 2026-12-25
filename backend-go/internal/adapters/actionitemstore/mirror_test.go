package actionitemstore_test

import "testing"

func TestCompletionMirrorsLinkedAndLegacyConversationRows(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "old", "completed": false, "conversation_id": "c"})
	ref := a.docs.Raw.Doc("users/" + a.uid + "/conversations/c")
	rows := []any{
		map[string]any{"target_task_id": "a", "description": "different"},
		map[string]any{"description": "old"},
		map[string]any{"target_task_id": "b", "description": "old"},
	}
	if _, err := ref.Set(t.Context(), map[string]any{"structured": map[string]any{"action_items": rows}}); err != nil {
		t.Fatal(err)
	}
	check := func(done bool, previous string) string {
		t.Helper()
		snap, err := ref.Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		revision, ok := snap.Data()["user_action_items_revision"].(string)
		if !ok || len(revision) != 32 || revision == previous {
			t.Fatalf("revision = %q", revision)
		}
		var data struct {
			Structured struct {
				Items []map[string]any `firestore:"action_items"`
			} `firestore:"structured"`
		}
		if err := snap.DataTo(&data); err != nil {
			t.Fatal(err)
		}
		got := data.Structured.Items
		if len(got) != 3 || got[2]["completed"] != nil {
			t.Fatalf("rows = %v", got)
		}
		for _, row := range got[:2] {
			if row["completed"] != done || (row["completed_at"] != nil) != done {
				t.Fatalf("row = %v", row)
			}
		}
		return revision
	}
	change := item("a")
	change.body = `{"status":"completed","description":"new"}`
	a.ok(t, "PATCH /v1/action-items/{action_item_id}", change)
	rev := check(true, "")
	a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[{"id":"a","description":"old","completed":false}]}`})
	rev = check(false, rev)
	change = item("a")
	change.query = map[string]string{"completed": "true"}
	a.ok(t, "PATCH /v1/action-items/{action_item_id}/completed", change)
	check(true, rev)
	if _, ok, err := a.redis.Get(t.Context(), "people_stats:v1:"+a.uid+":generation"); err != nil || !ok {
		t.Fatalf("people stats generation missing: %v", err)
	}
}
