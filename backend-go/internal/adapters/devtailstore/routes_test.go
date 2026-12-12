package devtailstore

import (
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestMemoryLifecycle(t *testing.T) {
	f := openFixture(t)
	f.request(t, create, memories, `{"content":"blocked"}`, 403)
	key := f.memoryKey(t)
	d := f.request(t, create, memories, `{"content":" note ","visibility":"public"}`, 200)
	id := text(d["id"])
	if d["content"] != "note" || d["category"] != "manual" || !f.public {
		t.Fatal(d)
	}
	batch := f.request(t, create, memories+"/batch", `{"memories":[{"content":"one"},{"content":"two","category":"work"}]}`, 200)
	if batch["created_count"] != 2.0 || f.captured != 3 {
		t.Fatal(batch)
	}
	f.request(t, create, memories+"/batch", `{"memories":[]}`, 200)
	d = f.request(t, http.MethodPatch, memories+"/"+id, `{"content":" new ","visibility":"private","tags":["x"],"category":"system"}`, 200)
	if d["content"] != "new" || d["visibility"] != "private" || d["category"] != "system" {
		t.Fatal(d)
	}
	f.results = Results{Vectors: true, Hits: []Hit{{id, .123456}, {id, .9}, {"absent", 1}}}
	d = f.request(t, http.MethodGet, memories+"/vector/search?query=a&limit=99", "", 200)
	if d["effective_limit"] != 20.0 || d["returned_count"] != 1.0 || !strings.Contains(render(d), "0.1235") {
		t.Fatal(d)
	}
	d = f.request(t, http.MethodGet, memories+"/search?query=a", "", 200)
	if !strings.Contains(render(d), "new") || strings.Contains(render(d), "promotion") {
		t.Fatal(d)
	}
	f.request(t, remove, memories+"/"+id, "", 200)
	d = f.request(t, http.MethodGet, memories+"/search?query=a", "", 200)
	if d["message"] == nil || strings.Contains(render(d), "new") {
		t.Fatal(d)
	}
	f.request(t, remove, keys+"/"+key, "", 204)
	f.request(t, http.MethodGet, memories+"/search?query=a", "", 403)
}

func TestActions(t *testing.T) {
	f := openFixture(t)
	d := f.request(t, create, actions, `{"description":" do ","due_at":"`+due+`"}`, 200)
	path := actions + "/" + text(d["id"])
	if d["description"] != "do" || len(f.reminders) != 1 || f.reminders[0].Due == nil {
		t.Fatal(d)
	}
	batch := f.request(t, create, actions+"/batch", `{"action_items":[{"description":"a"},{"description":"b","due_at":"`+due+`"}]}`, 200)
	if batch["created_count"] != 2.0 || len(f.reminders) != 2 {
		t.Fatal(batch)
	}
	d = f.request(t, http.MethodPatch, path, `{"completed":true,"due_at":null}`, 200)
	if d["completed_at"] == nil || d["due_at"] != nil || !f.reminders[2].Completed {
		t.Fatal(d)
	}
	f.request(t, remove, path, "", 200)
	if len(f.reminders) != 4 || !f.reminders[3].Deleted {
		t.Fatal(f.reminders)
	}
	f.request(t, remove, path, "", 404)
	f.seed(t, "action_items/locked", doc{"is_locked": true})
	f.request(t, remove, actions+"/locked", "", 402)
	f.request(t, http.MethodPatch, actions+"/locked", `{"description":"x"}`, 402)
	if _, ok, err := f.s.Redis.Get(t.Context(), "ail:ver:"+owner); err != nil || !ok {
		t.Fatal("missing invalidation", err)
	}
}

func TestConversations(t *testing.T) {
	f := openFixture(t)
	f.seed(t, "conversations/c", doc{"created_at": f.s.Clock.Now(), "structured": doc{"overview": "ok"}, "transcript_segments": "secret", "folder_id": "f"})
	f.seed(t, "folders/f", doc{"name": "Work"})
	f.seed(t, "conversations/l", doc{"is_locked": true, "created_at": f.s.Clock.Now()})
	f.results = Results{Vectors: true, Keyword: true, Hits: []Hit{{"c", 1}, {"l", 1}}}
	path := conversations + "/c"
	d := f.request(t, http.MethodPatch, path, `{"title":" New ","discarded":false}`, 200)
	if nested(d, "structured")["title"] != "New" || d["folder_name"] != "Work" || strings.Contains(render(d), "secret") {
		t.Fatal(d)
	}
	d = f.request(t, http.MethodGet, conversations+"/search?query=a&start_date="+due, "", 200)
	if !strings.Contains(render(d), "New") || strings.Contains(render(d), "secret") || d["search_coverage"] != "summary_vectors_and_keyword" {
		t.Fatal(d)
	}
	f.request(t, remove, conversations+"/l", "", 402)
	f.request(t, remove, path, "", 200)
	if len(f.cleaned) != 3 || !f.b.Exists(t, "users/"+owner+"/deleted_conversations/c") || f.b.Exists(t, "users/"+owner+"/conversations/c") {
		t.Fatal("cleanup")
	}
	f.request(t, remove, path, "", 404)
}

func TestGoalProgress(t *testing.T) {
	f := openFixture(t)
	d := f.request(t, create, goalPath, `{"title":" Walk ","goal_type":"numeric","target_value":12}`, 200)
	id := text(d["id"])
	if !strings.HasPrefix(id, "goal_") || d["desired_outcome"] != "Walk" {
		t.Fatal(d)
	}
	path := goalPath + "/" + id
	f.request(t, http.MethodPatch, path, `{"title":"Run"}`, 200)
	d = f.request(t, http.MethodPatch, path+"/progress?current_value=5", "", 200)
	if d["current_value"] != 5.0 || d["title"] != "Run" || !f.b.Exists(t, "users/"+owner+"/goals/"+id+"/goal_history/2026-10-13") {
		t.Fatal(d)
	}
	f.request(t, remove, path, "", 200)
	if f.get(t, "users/"+owner+"/goals/"+id)["is_active"] != false {
		t.Fatal("still active")
	}
	f.request(t, remove, goalPath+"/missing", "", 404)
}

func TestDeletionFence(t *testing.T) {
	f := openFixture(t)
	id := f.memoryKey(t)
	f.b.Mark(t, owner, doc{"wipe_status": "pending_deletion"})
	f.request(t, create, keys, `{"name":"refuse"}`, 403)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: f.principal})
	for _, w := range []devtail.Change{
		{Resource: "keys", Method: remove, ID: id},
		{Resource: "goals", Method: create, Rows: []doc{{"title": "x"}}},
		{Resource: "memories", Method: create, Rows: []doc{{"content": "x"}}},
		{Resource: "action_items", Method: create, Rows: []doc{{"description": "x"}}},
		{Resource: "conversations", Method: remove, ID: "c"},
	} {
		if _, err := f.s.Change(t.Context(), call, w); !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Fatalf("%s: %v", w.Resource, err)
		}
	}
	if !f.b.Exists(t, "dev_api_keys/"+id) || f.captured != 0 || len(f.cleaned) > 0 {
		t.Fatal("side effects escaped gate")
	}
}
func render(d doc) string {
	b, err := json.Marshal(d)
	if err != nil {
		return ""
	}
	return string(b)
}
