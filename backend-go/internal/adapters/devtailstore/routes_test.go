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
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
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

func TestKeywordOnlyConversationSearch(t *testing.T) {
	f := openFixture(t)
	f.seed(t, "conversations/c", doc{"created_at": f.s.Clock.Now(), "structured": doc{"title": "Topic"}})
	f.results = Results{Keyword: true, Hits: []Hit{{ID: "c"}}}
	d := f.request(t, http.MethodGet, conversations+"/search?query=Topic", "", 200)
	if d["search_coverage"] != "keyword_only" || !strings.Contains(render(d), "Topic") {
		t.Fatal(d)
	}
}

func TestConversations(t *testing.T) {
	f := openFixture(t)
	start := f.s.Clock.Now().UTC()
	f.seed(t, "conversations/c", doc{"created_at": start, "started_at": start, "structured": doc{"overview": "ok"}, "transcript_segments": "secret", "folder_id": "f"})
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
	parts := []string{"live", "retired", transcriptparts.MarkerID}
	for _, part := range parts {
		f.seed(t, "conversations/c/transcript_parts/"+part, doc{"blob": []byte("part")})
	}
	f.request(t, remove, path, "", 200)
	for _, part := range parts {
		if f.b.Exists(t, "users/"+owner+"/conversations/c/transcript_parts/"+part) {
			t.Fatalf("a transcript part survived its conversation: %s", part)
		}
	}
	if len(f.cleaned) != 3 || !f.b.Exists(t, "users/"+owner+"/deleted_conversations/c") || f.b.Exists(t, "users/"+owner+"/conversations/c") {
		t.Fatal("cleanup")
	}
	if f.get(t, "users/"+owner+"/deleted_conversations/c")["started_at"] != start {
		t.Fatal("lost recording start")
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

func TestConversationCleanupRetry(t *testing.T) {
	f := openFixture(t)
	f.seed(t, "conversations/retry", doc{"created_at": f.s.Clock.Now()})
	path := conversations + "/retry"
	f.effectErr = errors.New("index unavailable")
	f.request(t, remove, path, "", 500)
	f.effectErr = nil
	f.request(t, remove, path, "", 200)
	if len(f.cleaned) != 5 || f.cleaned[0] != f.cleaned[2] || f.cleaned[1] != f.cleaned[3] || !strings.HasPrefix(f.cleaned[4], "chunks") {
		t.Fatal(f.cleaned)
	}
	f.request(t, remove, path, "", 404)
}

func TestCreateReplay(t *testing.T) {
	f := openFixture(t)
	f.memoryKey(t)
	f.key = "stable"
	f.effectErr = errors.New("capture unavailable")
	const body = `{"content":"remember"}`
	f.request(t, create, memories, body, 500)
	f.effectErr = nil
	for range 2 {
		if id := f.request(t, create, memories, body, 200)["id"]; id != f.capturedIDs[0] {
			t.Fatal(id)
		}
	}
	if len(f.capturedIDs) != 2 || f.operations[0] != f.operations[1] {
		t.Fatal(f.capturedIDs)
	}
	f.request(t, create, memories, `{"content":"other"}`, 409)
}

func TestActionBatchRetryWithoutKey(t *testing.T) {
	f := openFixture(t)
	const batch = `{"action_items":[{"description":"one","due_at":"` + due + `"},{"description":"two"}]}`
	f.effectErr = errors.New("schedule unavailable")
	f.request(t, create, actions+"/batch", batch, 500)
	f.effectErr = nil
	f.request(t, create, actions+"/batch", batch, 200)
	docs, err := f.b.Raw.Collection("users/" + owner + "/action_items").Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 2 || len(f.reminders) != 2 || f.reminders[0].ID != f.reminders[1].ID || f.operations[0] != f.operations[1] {
		t.Fatal(err, len(docs), f.reminders)
	}
	f.request(t, create, actions+"/batch", batch, 200)
	if f.reminders[2].ID == f.reminders[0].ID {
		t.Fatal("completed unkeyed request suppressed a new create")
	}
}

func TestCancelDespiteCacheFailure(t *testing.T) {
	f := openFixture(t)
	f.seed(t, "action_items/retry", doc{"due_at": f.s.Clock.Now()})
	path := actions + "/retry"
	key := "ail:ver:" + owner
	if _, err := f.s.Redis.Do(t.Context(), "SET", key, "invalid", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	f.request(t, remove, path, "", 500)
	if len(f.reminders) != 1 || !f.reminders[0].Deleted {
		t.Fatal(f.reminders)
	}
	if _, err := f.s.Redis.Del(t.Context(), key); err != nil {
		t.Fatal(err)
	}
	f.effectErr = errors.New("cancel unavailable")
	f.request(t, remove, path, "", 500)
	f.effectErr = nil
	f.request(t, remove, path, "", 200)
	if len(f.operations) != 3 || f.operations[0] != f.operations[2] {
		t.Fatal(f.operations)
	}
	f.request(t, remove, path, "", 404)
}
