package actionitemstore_test

import (
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

// backend/database/action_items.py:204-210 and :354-379: Python answers a hidden task as one that
// does not exist, on the share routes and on every single-task route.
func TestAHiddenTaskIsAnsweredAsOneThatDoesNotExist(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	recipient := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid + "-recipient"}, Unit: "action-items", Method: "POST", Pattern: "/v1/action-items/accept"})
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}, Unit: "action-items", Method: "GET", Pattern: "/v1/action-items/shared/{token}"})
	for name, marker := range map[string]map[string]any{
		"quarantined": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"hidden": {"hidden": true}, "suppressed": {"suppressed": true},
	} {
		row := map[string]any{"description": "synthetic", "completed": false}
		maps.Copy(row, marker)
		a.seed(t, name, row)
		token, err := a.store.PutShare(t.Context(), a.call, "Sam", []string{name})
		if err != nil {
			t.Fatal(err)
		}
		if gone := a.refused(t, public, "GET /v1/action-items/shared/{token}", request{path: map[string]string{"token": token}}); gone.Status != 404 {
			t.Errorf("%s: preview = %v", name, gone)
		}
		if gone := a.refused(t, recipient, "POST /v1/action-items/accept", request{body: `{"token":"` + token + `"}`}); gone.Status != 404 || gone.Detail != "Shared tasks were deleted or not found" {
			t.Errorf("%s: accept = %v", name, gone)
		}
		for route, r := range map[string]request{
			"GET /v1/action-items/{action_item_id}":             {},
			"PATCH /v1/action-items/{action_item_id}":           {body: `{"description":"new"}`},
			"PATCH /v1/action-items/{action_item_id}/completed": {query: map[string]string{"completed": "true"}},
			"DELETE /v1/action-items/{action_item_id}":          {},
			"POST /v1/action-items/share":                       {body: `{"task_ids":["` + name + `"]}`},
		} {
			r.path = map[string]string{"action_item_id": name}
			if refused := a.refused(t, a.call, route, r); refused.Status != 404 || refused.Detail != "Action item not found" {
				t.Errorf("%s: %s = %v", name, route, refused)
			}
		}
		synced := a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[{"id":"` + name + `","exported":true}]}`})
		if synced["updated_count"] != float64(0) || !slices.Equal(texts(synced["missing_ids"]), []string{name}) {
			t.Errorf("%s: sync = %v", name, synced)
		}
		moved := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[{"id":"` + name + `","sort_order":3}]}`})
		if moved["updated_count"] != float64(0) || !slices.Equal(texts(moved["missing_ids"]), []string{name}) {
			t.Errorf("%s: reorder = %v", name, moved)
		}
		a.keepsHidden(t, name)
	}
	a.seed(t, "shown", map[string]any{"description": "synthetic", "completed": false})
	for route, query := range map[string]map[string]string{
		"GET /v1/action-items": nil, "GET /v1/action-items/ids": {"completed": "false"},
		"GET /v1/action-items/search": {"query": "synthetic"},
	} {
		if body := fmt.Sprint(a.ok(t, route, request{query: query})); strings.Contains(body, "reason") || strings.Contains(body, "quarantined") {
			t.Errorf("%s names a hidden task: %s", route, body)
		}
	}
}

// keepsHidden deletes a hidden, locked task together with others: it stays, and the answer is that
// of an ID that does not exist, in one transaction and in several.
func (a api) keepsHidden(t *testing.T, name string) {
	t.Helper()
	before := a.stored(t, name)
	before["is_locked"] = true
	a.seed(t, name, before)
	for _, more := range []int{0, 499} {
		ids := make([]string, 0, more+2)
		for i := range more {
			ids = append(ids, fmt.Sprintf("absent-%d", i))
		}
		ids = append(ids, name, "beside-"+name)
		a.seed(t, "beside-"+name, map[string]any{"description": "synthetic"})
		body, err := json.Marshal(map[string]any{"ids": ids})
		if err != nil {
			t.Fatal(err)
		}
		gone := a.ok(t, "POST /v1/action-items/batch-delete", request{body: string(body)})
		if gone["status"] != "Ok" || gone["deleted_count"] != float64(len(ids)) || !slices.Equal(texts(gone["deleted_ids"]), ids) {
			t.Errorf("%s: batch delete of %d = %v %v", name, len(ids), gone["status"], gone["deleted_count"])
		}
		if !maps.Equal(a.stored(t, name), before) || a.stored(t, "beside-"+name) != nil {
			t.Errorf("%s: batch delete of %d removed the wrong rows", name, len(ids))
		}
	}
}

// Asking for the tasks of a recording with the pre-pairing mark gives what an unknown recording gives.
func TestTasksOfAnEarlyRecordingAreNotListed(t *testing.T) {
	t.Parallel()
	a := serve(t, options{search: []string{"marked", "task-later"}})
	for id, mark := range map[string]map[string]any{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}, "later": {"title": "x"},
	} {
		if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/"+id).Set(t.Context(), mark); err != nil {
			t.Fatal(err)
		}
		a.seed(t, "task-"+id, map[string]any{"description": "synthetic", "completed": false, "conversation_id": id})
	}
	for id, want := range map[string]int{"flag": 0, "reason": 0, "unknown": 0, "later": 1} {
		body := a.ok(t, "GET /v1/action-items", request{query: map[string]string{"conversation_id": id}})
		if rows := cast[[]any](body["action_items"]); len(rows) != want {
			t.Errorf("%s: %v", id, body)
		}
	}
	a.seed(t, "marked", map[string]any{"description": "synthetic", "completed": false, "pre_pairing_quarantined": true, "idempotency_key": "key"})
	if ids := texts(a.ok(t, "GET /v1/action-items/ids", request{})["ids"]); slices.Contains(ids, "marked") || !slices.Contains(ids, "task-later") {
		t.Errorf("ids = %v", ids)
	}
	found := a.ok(t, "GET /v1/action-items/search", request{query: map[string]string{"query": "synthetic"}})
	if rows := listed(found); !slices.Equal(rows, []string{"task-later"}) {
		t.Errorf("search = %v", rows)
	}
	made := a.ok(t, "POST /v1/action-items", request{headers: map[string]string{"Idempotency-Key": "key"}, body: `{"description":"new"}`})
	if made["id"] == "marked" || made["description"] != "new" {
		t.Errorf("a retry key answered with a marked task: %v", made)
	}
}

func TestSourceDeletionBetweenListAndConditionalRequest(t *testing.T) {
	t.Parallel()
	a := serve(t, options{search: []string{"gone", "live"}})
	a.seed(t, "gone", map[string]any{"description": "gone", "completed": false, "evidence_refs": []any{map[string]any{"kind": "conversation", "id": "c"}}})
	a.seed(t, "live", map[string]any{"description": "live", "completed": false})
	first, err := a.do(t, a.call, "GET /v1/action-items", request{})
	if err != nil || len(listed(decoded(t, first))) != 2 {
		t.Fatalf("initial page: %+v %v", first, err)
	}
	for _, path := range []string{"conversations/c", "deleted_conversations/c"} {
		if _, setErr := a.docs.Raw.Doc("users/"+a.uid+"/"+path).Set(t.Context(), map[string]any{"id": "c"}); setErr != nil {
			t.Fatal(setErr)
		}
	}
	tag := first.Header["ETag"]
	second, err := a.do(t, a.call, "GET /v1/action-items", request{headers: map[string]string{"If-None-Match": tag}})
	if err != nil || second.Status == 304 || second.Header["ETag"] == tag || !slices.Equal(listed(decoded(t, second)), []string{"live"}) {
		t.Fatalf("stale cache hit: %+v %v", second, err)
	}
	for route, q := range map[string]map[string]string{"GET /v1/action-items": {"completed": "false"}, "GET /v1/action-items/search": {"query": "x"}, "GET /v1/action-items/ids": {"completed": "false"}} {
		body := a.ok(t, route, request{query: q})
		ids := listed(body)
		if strings.HasSuffix(route, "/ids") {
			ids = texts(body["ids"])
		}
		if !slices.Equal(ids, []string{"live"}) {
			t.Fatalf("%s: %v", route, body)
		}
	}
	if ids := texts(a.ok(t, "GET /v1/action-items/ids", request{})["ids"]); len(ids) != 2 {
		t.Fatalf("census %v", ids)
	}
	before := a.cache(t)
	for route, r := range map[string]request{
		"PATCH /v1/action-items/{action_item_id}":                    {body: `{"description":"changed"}`},
		"PATCH /v1/action-items/{action_item_id}/completed":          {query: map[string]string{"completed": "true"}},
		"DELETE /v1/action-items/{action_item_id}":                   {},
		"POST /v1/action-items/share":                                {body: `{"task_ids":["gone"]}`},
		"GET /v1/conversations/{conversation_id}/action-items":       {},
		"GET /v1/conversations/{conversation_id}/action-items/count": {},
	} {
		r.path = map[string]string{"action_item_id": "gone", "conversation_id": "c"}
		if got := a.refused(t, a.call, route, r); got.Status != 404 {
			t.Fatalf("%s: %v", route, got)
		}
	}
	if a.cache(t) != before || a.stored(t, "gone")["description"] != "gone" || a.stored(t, "live")["description"] != "live" {
		t.Fatal("refusal changed tasks or versions")
	}
}

func TestPendingSyncClearsOnlyAnInvisiblePendingExport(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/deleted_conversations/gone").Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"pending", "locked", "exported", "live"} {
		row := map[string]any{"description": id, "sync_requested": true, "source_conversation_id": "gone", "is_locked": id == "locked", "exported": id == "exported", "export_platform": "apple_reminders"}
		if id == "live" {
			delete(row, "source_conversation_id")
		}
		a.seed(t, id, row)
	}
	before := a.cache(t)
	body := a.ok(t, "GET /v1/action-items/pending-sync", request{})
	if !slices.Equal(listedIn(body, "pending_export"), []string{"live"}) || len(listedIn(body, "synced_items")) != 0 {
		t.Fatal(body)
	}
	after := a.cache(t)
	if after.listVersion != before.listVersion+1 || after.pageVersion == before.pageVersion || after.writers != 0 {
		t.Fatal(after)
	}
	if row := a.stored(t, "pending"); row["sync_requested"] != false || row["updated_at"] != a.now || row["description"] != "pending" {
		t.Fatal(row)
	}
	for _, id := range []string{"locked", "exported", "live"} {
		if row := a.stored(t, id); row["sync_requested"] != true || row["updated_at"] != nil {
			t.Fatal(row)
		}
	}
	a.ok(t, "GET /v1/action-items/pending-sync", request{})
	if a.cache(t) != after {
		t.Fatal("read-only retry invalidated cache")
	}
}

func TestIDsRefuseTruncatedReconciliation(t *testing.T) {
	t.Parallel()
	a := serve(t, options{maxDocuments: 1})
	for _, id := range []string{"a", "z"} {
		a.seed(t, id, map[string]any{"completed": false})
	}
	for _, q := range []map[string]string{nil, {"completed": "false"}} {
		got := a.refused(t, a.call, "GET /v1/action-items/ids", request{query: q})
		if got.Status != 503 || got.Detail != "Action items temporarily unavailable" {
			t.Fatalf("truncated census: %+v", got)
		}
	}
}

func TestBatchDeleteLeavesSourceHiddenTaskIntact(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/deleted_conversations/gone").Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	a.seed(t, "hidden-by-source", map[string]any{"description": "hidden", "conversation_id": "gone"})
	a.seed(t, "visible-task", map[string]any{"description": "live"})
	a.ok(t, "POST /v1/action-items/batch-delete", request{body: `{"ids":["hidden-by-source","visible-task"]}`})
	if row := a.stored(t, "hidden-by-source"); row == nil || row["description"] != "hidden" {
		t.Fatalf("source-hidden task was modified or deleted: %v", row)
	}
	if row := a.stored(t, "visible-task"); row != nil {
		t.Fatalf("visible task should be deleted: %v", row)
	}
}

func TestListKeepsTasksWithDecimalStringOrder(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "legacy", map[string]any{"id": "legacy", "description": "Book train", "completed": false, "sort_order": "12", "indent_level": "1"})
	a.seed(t, "fraction", map[string]any{"id": "fraction", "description": "Invalid", "completed": false, "sort_order": "1.5"})
	body := a.ok(t, "GET /v1/action-items", request{})
	if got := listed(body); !slices.Equal(got, []string{"legacy"}) {
		t.Fatalf("listed %v", got)
	}
	row := cast[map[string]any](cast[[]any](body["action_items"])[0])
	if row["sort_order"] != 12.0 || row["indent_level"] != 1.0 {
		t.Fatalf("order = %v, indent = %v", row["sort_order"], row["indent_level"])
	}
}

// A withdrawn conversation has no tasks page of its own.
func TestTasksOfAWithdrawnConversation(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	for id, value := range map[string]any{"flag": true, "time": time.Now(), "unset": false} {
		if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/"+id).Set(t.Context(), map[string]any{"v3_owner_deleted": value}); err != nil {
			t.Fatal(err)
		}
		a.seed(t, "task-"+id, map[string]any{"description": "synthetic", "completed": false, "conversation_id": id})
		for _, route := range []string{"GET /v1/conversations/{conversation_id}/action-items", "GET /v1/conversations/{conversation_id}/action-items/count"} {
			in := request{path: map[string]string{"conversation_id": id}}
			if id == "unset" {
				a.ok(t, route, in)
			} else if gone := a.refused(t, a.call, route, in); gone.Status != 404 {
				t.Errorf("%s %s: %+v", id, route, gone)
			}
		}
	}
}
