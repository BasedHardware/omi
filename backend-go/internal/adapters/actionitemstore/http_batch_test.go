package actionitemstore_test

import (
	"slices"
	"testing"
)

func TestBatchReorderIsAllOrNothingAndReportsWhatItDidNotChange(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "A", "sort_order": int64(0)})
	a.seed(t, "b", map[string]any{"description": "B", "is_locked": true, "deleted": true})
	plain := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[{"id":"a","sort_order":3},{"id":"b","indent_level":2}]}`})
	if len(plain) != 2 || plain["status"] != "ok" || plain["updated_count"] != float64(2) {
		t.Errorf("a plain success must keep the short body: %v", plain)
	}
	if a.stored(t, "a")["sort_order"] != int64(3) || a.stored(t, "b")["indent_level"] != int64(2) {
		t.Error("reorder did not write; it has no deleted or locked check")
	}
	detail := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[{"id":"a","sort_order":5},{"id":"gone","sort_order":1},{"id":"b"},{"id":"absent-noop"}]}`})
	if detail["updated_count"] != float64(1) || !slices.Equal(texts(detail["updated_ids"]), []string{"a"}) ||
		!slices.Equal(texts(detail["missing_ids"]), []string{"gone"}) || !slices.Equal(texts(detail["noop_ids"]), []string{"b", "absent-noop"}) {
		t.Errorf("receipt = %v", detail)
	}
	if a.stored(t, "gone") != nil {
		t.Error("reorder created a document for an id that does not exist")
	}
	if empty := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[]}`}); empty["updated_count"] != float64(0) {
		t.Errorf("empty batch = %v", empty)
	}
}

func texts(value any) []string {
	list := cast[[]any](value)
	out := make([]string, 0, len(list))
	for _, entry := range list {
		out = append(out, cast[string](entry))
	}
	return out
}

func TestSyncBatchWritesOnlyLiveUnlockedItems(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "live", map[string]any{"description": "old", "completed": false, "sync_requested": true})
	a.seed(t, "locked", map[string]any{"description": "old", "is_locked": true})
	a.seed(t, "removed", map[string]any{"description": "old", "deleted": true})
	a.seed(t, "untouched", map[string]any{"description": "old"})
	got := a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[
		{"id":"live","description":"new","completed":true,"exported":true,"export_platform":"apple_reminders","apple_reminder_id":"r-1"},
		{"id":"locked","description":"new"},{"id":"removed","description":"new"},{"id":"never","completed":true},{"id":"untouched"}]}`})
	if got["updated_count"] != float64(1) || !slices.Equal(texts(got["updated_ids"]), []string{"live"}) ||
		!slices.Equal(texts(got["missing_ids"]), []string{"never", "removed"}) || !slices.Equal(texts(got["locked_ids"]), []string{"locked"}) {
		t.Errorf("receipt = %v", got)
	}
	live := a.stored(t, "live")
	if live["description"] != "new" || live["completed"] != true || live["status"] != "completed" || live["sync_requested"] != false ||
		live["apple_reminder_id"] != "r-1" {
		t.Errorf("live = %v", live)
	}
	for _, id := range []string{"locked", "removed", "untouched"} {
		if a.stored(t, id)["description"] != "old" || a.stored(t, id)["updated_at"] != nil {
			t.Errorf("%s was written: %v", id, a.stored(t, id))
		}
	}
	pending := a.ok(t, "GET /v1/action-items/pending-sync", request{})
	if len(listedIn(pending, "pending_export")) != 0 || !slices.Equal(listedIn(pending, "synced_items"), []string{"live"}) {
		t.Errorf("pending-sync = %v", pending)
	}
}

func listedIn(body map[string]any, name string) []string {
	return listed(map[string]any{"action_items": body[name]})
}

func TestBatchDeleteRefusesALockedItemBeforeDeletingAnything(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "A"})
	a.seed(t, "locked", map[string]any{"description": "L", "is_locked": true})
	refusal := a.refused(t, a.call, "POST /v1/action-items/batch-delete", request{body: `{"ids":["a","locked"]}`})
	if refusal.Status != 402 || refusal.Detail != "A paid plan is required to delete locked action items." || a.stored(t, "a") == nil {
		t.Errorf("refusal = %v %v; a still stored: %v", refusal, refusal.Detail, a.stored(t, "a") != nil)
	}
	got := a.ok(t, "POST /v1/action-items/batch-delete", request{body: `{"ids":["a","never-existed"]}`})
	if got["status"] != "Ok" || got["deleted_count"] != float64(2) || !slices.Equal(texts(got["deleted_ids"]), []string{"a", "never-existed"}) {
		t.Errorf("batch delete = %v: every requested id is reported deleted", got)
	}
	if a.stored(t, "a") != nil || a.stored(t, "locked") == nil {
		t.Error("batch delete removed the wrong rows")
	}
}

func TestConversationRoutesGateOnTheConversationThenReadAndCountItsItems(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	conversation := func(id string, fields map[string]any) request {
		if fields != nil {
			if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/"+id).Set(t.Context(), fields); err != nil {
				t.Fatal(err)
			}
		}
		return request{path: map[string]string{"conversation_id": id}}
	}
	routes := []string{
		"GET /v1/conversations/{conversation_id}/action-items", "GET /v1/conversations/{conversation_id}/action-items/count",
	}
	for _, route := range routes {
		if missing := a.refused(t, a.call, route, conversation("never", nil)); missing.Status != 404 || missing.Detail != "Conversation not found" {
			t.Errorf("%s for no conversation = %v %v", route, missing, missing.Detail)
		}
		if locked := a.refused(t, a.call, route, conversation("paid", map[string]any{"is_locked": true})); locked.Status != 402 ||
			locked.Detail != "A paid plan is required to access this conversation." {
			t.Errorf("%s for a locked conversation = %v %v", route, locked, locked.Detail)
		}
	}
	c1 := conversation("c1", map[string]any{"title": "x"})
	a.seed(t, "open", map[string]any{"description": "o", "completed": false, "conversation_id": "c1"})
	a.seed(t, "done", map[string]any{"description": "d", "completed": true, "conversation_id": "c1"})
	a.seed(t, "removed", map[string]any{"description": "r", "completed": true, "deleted": true, "conversation_id": "c1"})
	a.seed(t, "marked", map[string]any{"description": "m", "completed": true, "pre_pairing_quarantined": true, "conversation_id": "c1"})
	a.seed(t, "elsewhere", map[string]any{"description": "e", "conversation_id": "c2"})
	items := a.ok(t, routes[0], c1)
	if !slices.Equal(listed(items), []string{"open", "done"}) || items["conversation_id"] != "c1" {
		t.Errorf("conversation items = %v", items)
	}
	if counts := a.ok(t, routes[1], c1); counts["total"] != float64(2) || counts["completed"] != float64(1) || counts["incomplete"] != float64(1) {
		t.Errorf("counts = %v", counts)
	}
}

func TestBatchCreateWritesEveryItemOrNone(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/c1").Set(t.Context(), map[string]any{"title": "x"}); err != nil {
		t.Fatal(err)
	}
	refusal := a.refused(t, a.call, "POST /v1/action-items/batch", request{
		body: `[{"description":"A","conversation_id":"c1"},{"description":"B","conversation_id":"gone"}]`,
	})
	if refusal.Status != 404 || refusal.Detail != "Task source conversation is unavailable." || a.stored(t, "item0001") != nil {
		t.Errorf("refusal = %v %v; first item stored: %v", refusal, refusal.Detail, a.stored(t, "item0001") != nil)
	}
	got := a.ok(t, "POST /v1/action-items/batch", request{body: `[{"description":"A","conversation_id":"c1"},{"description":"B","completed":true}]`})
	if got["created_count"] != float64(2) || len(listed(got)) != 2 {
		t.Fatalf("batch create = %v", got)
	}
	second := a.stored(t, listed(got)[1])
	if second["status"] != "completed" || second["completed_at"] == nil || second["source"] != "manual" {
		t.Errorf("second item = %v", second)
	}
	if empty := a.ok(t, "POST /v1/action-items/batch", request{body: `[]`}); empty["created_count"] != float64(0) || len(listed(empty)) != 0 {
		t.Errorf("empty batch = %v", empty)
	}
}

func TestReorderKeepsEarlierEditsToTheSameTask(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"sort_order": int64(5), "indent_level": int64(2)})
	got := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[
		{"id":"a","sort_order":4},{"id":"a","indent_level":0},{"id":"a","sort_order":1},{"id":"a"}]}`})
	row := a.stored(t, "a")
	if row["sort_order"] != int64(1) || row["indent_level"] != int64(0) {
		t.Errorf("stored task = %v", row)
	}
	if got["updated_count"] != float64(3) || !slices.Equal(texts(got["updated_ids"]), []string{"a", "a", "a"}) ||
		!slices.Equal(texts(got["noop_ids"]), []string{"a"}) {
		t.Errorf("receipt = %v", got)
	}
}

func TestSyncBatchKeepsEarlierEditsToTheSameTask(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "old", "completed": false, "sync_requested": true})
	got := a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[
		{"id":"a","description":"first","exported":true},
		{"id":"a","description":"final"},
		{"id":"a","completed":true},{"id":"a"}]}`})
	row := a.stored(t, "a")
	if row["description"] != "final" || row["completed"] != true || row["status"] != "completed" || row["sync_requested"] != false {
		t.Errorf("stored task = %v", row)
	}
	if got["updated_count"] != float64(3) {
		t.Errorf("receipt = %v", got)
	}
	if _, meta, found := a.job(t, actionitemstoreEffectsKey(a.call, "a")); !found || !slices.Equal(meta.VectorIDs, []string{"a"}) {
		t.Errorf("expected one description refresh, got %v", meta)
	}
}
