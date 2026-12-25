package searchtoolsstore_test

import (
	"errors"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	st "github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestRoutes(t *testing.T) {
	b := open(t, nil)
	for _, tc := range []struct{ method, path, body, want string }{
		{"GET", "/v1/tools/conversations?offset=2&include_transcript=no", "", "recent"},
		{"POST", "/v1/tools/conversations/search", `{"query":"topic","transcript_query":"literal"}`, "topic"},
		{"POST", "/v1/tools/conversations/search-chunks", `{"query":"topic"}`, "one two"},
		{"POST", "/v1/tools/conversations/search-chunks", `{"query":""}`, "No transcript excerpts"},
		{"GET", "/v1/tools/memories", "", "No memories available"},
		{"POST", "/v1/tools/memories/search", `{"query":"old","view":"history"}`, "history"},
		{"POST", "/v1/tools/calendar-events", `{"title":"Meeting","start_time":"2026-01-01T01:00:00Z","end_time":"2026-01-01T02:00:00Z"}`, `"is_error":false`},
		{"GET", "/v1/agent/tools", "", "external"},
		{"POST", "/v1/agent/execute-tool", `{"tool_name":"get_memories_tool","params":{"config":{"user_id":"other"}}}`, "No memories available"},
		{"POST", "/v1/agent/execute-tool", `{"tool_name":"external"}`, "Tool execution failed"},
		{"GET", "/memory/search?query=x&view=history", "", "short_term"},
		{"GET", "/memory/archive/search?include_archive=1", "", `"archive_capability_granted":true`},
		{"GET", "/memory/vector/search?query=needle", "", "needle"},
	} {
		t.Run(tc.method+tc.path, func(t *testing.T) {
			w := b.request(t, tc.method, tc.path, tc.body, apitest.Bearer(owner), 200, tc.want)
			text := w.Body.String()
			if strings.Contains(text, "config") || strings.Contains(text, "secret") || strings.Contains(text, "sensitive") || strings.Count(text, "source_id") > 1 || len(b.svc.invoked) > 0 {
				t.Fatal(text)
			}
		})
	}
}

func TestRetrievalWithoutVectorProjection(t *testing.T) {
	b := open(t, nil)
	auth := apitest.Bearer(owner)
	b.put(t, "users/"+owner+"/memory_control/state", st.Object{
		"grants": st.Object{"omi_chat": st.Object{"default_memory": true}},
	})
	b.request(t, "GET", "/memory/search?query=topic", "", auth, 200, "short_term")
	b.request(t, "GET", "/v1/tools/conversations?offset=2&include_transcript=no", "", auth, 200, "recent")
	b.request(t, "POST", "/v1/tools/conversations/search", `{"query":"topic","transcript_query":"literal"}`, auth, 200, "topic")
	b.request(t, "GET", "/memory/vector/search?query=topic", "", auth, 403, "missing_vector_projection_commit_id")
	if b.svc.calls != 0 {
		t.Fatalf("vector candidate requests without projection = %d", b.svc.calls)
	}
}

func TestOverview(t *testing.T) {
	b := open(t, nil)
	const base = "users/" + owner + "/"
	b.put(t, base+"folders/f", st.Object{"name": "Work", "order": 1})
	b.put(t, base+"conversations/c", st.Object{"starred": true, "discarded": false, "folder_id": "f", "geolocation": st.Object{"latitude": 1.25}})
	b.put(t, base+"conversations/gone", st.Object{"starred": true, "discarded": false, "deleted": true})
	b.put(t, base+"conversations/discard", st.Object{"starred": true, "discarded": true})
	at := st.Object{"latitude": 1.25}
	b.put(t, base+"conversations/place-discarded", st.Object{"discarded": true, "geolocation": at})
	b.put(t, base+"conversations/place-recording", st.Object{"recording": true, "geolocation": at})
	b.put(t, base+"conversations/place-deleted", st.Object{"deleted": true, "geolocation": at})
	b.put(t, base+"conversations/place-both", st.Object{"deleted": true, "recording": true, "geolocation": at})
	b.put(t, "users/another-user/people/p", st.Object{"name": "Other"})
	b.put(t, base+"memories/legacy", st.Object{"active": true})
	w := b.request(t, "GET", "/v1/search/overview", "", apitest.Bearer(owner), 200, `"starred":1`)
	for _, want := range []string{`"count":1`, `"memories":1`, `"places":2`, `"people":0`, `"recaps":0`, "#6B7280"} {
		if !strings.Contains(w.Body.String(), want) {
			t.Error(w.Body.String())
		}
	}
	for _, id := range []string{"one", "two"} {
		b.put(t, base+"memory_items/"+id, st.Object{"status": "active"})
	}
	b.request(t, "GET", "/v1/search/overview", "", apitest.Bearer(owner), 200, `"memories":2`)
}

func TestRecentTasksWithoutVectorProjection(t *testing.T) {
	b := open(t, nil)
	const base = "users/" + owner + "/"
	b.put(t, base+"memory_control/state", st.Object{})
	now := b.store.Clock.Now()
	b.put(t, base+"action_items/a", st.Object{"description": "older", "created_at": now.Add(-time.Hour)})
	b.put(t, base+"action_items/z", st.Object{"description": "newest", "created_at": now})
	w := b.request(t, "GET", "/v1/tools/action-items?limit=1", "", apitest.Bearer(owner), 200, "newest")
	if strings.Contains(w.Body.String(), "older") {
		t.Fatal(w.Body.String())
	}
}

func TestTaskLifecycle(t *testing.T) {
	b := open(t, nil)
	auth := apitest.Bearer(owner)
	const tasks = "/v1/tools/action-items"
	b.request(t, "POST", tasks, `{"description":"x","conversation_id":"absent"}`, auth, 200, "not found")
	b.request(t, "POST", tasks, `{"description":"x","due_at":"2020-01-01T00:00:00Z"}`, auth, 200, "in the past")
	b.request(t, "POST", tasks, `{"description":"  Homework  "}`, auth, 200, "Added: Homework")
	docs, err := b.Raw.Collection("users/" + owner + "/action_items").Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 1 {
		t.Fatalf("docs %d %v", len(docs), err)
	}
	id := docs[0].Ref.ID
	if _, ok := docs[0].Data()["due_at"]; ok {
		t.Fatal("invented due date")
	}
	b.request(t, "GET", tasks+"?completed=false", "", auth, 200, id)
	b.request(t, "PATCH", tasks+"/"+id, `{"completed":true}`, apitest.Bearer("other-user"), 200, "not found")
	b.request(t, "PATCH", tasks+"/"+id, `{"completed":true,"description":"Done"}`, auth, 200, "marked as completed")
	b.request(t, "GET", tasks+"?completed=true", "", auth, 200, "Done")
	b.put(t, "users/"+owner+"/action_items/"+id, st.Object{"is_locked": true})
	b.request(t, "PATCH", tasks+"/"+id, `{"completed":false}`, auth, 200, "paid plan")
}

func TestGates(t *testing.T) {
	b := open(t, nil)
	auth := apitest.Bearer(owner)
	const state = "users/" + owner + "/memory_control/state"
	b.put(t, state, st.Object{"uid": owner})
	b.request(t, "GET", "/memory/vector/search?query=q", "", auth, 403, "missing_vector_projection_commit_id")
	b.put(t, state, st.Object{"grants": st.Object{"omi_chat": st.Object{"default_memory": true, "archive": false}}})
	b.request(t, "GET", "/memory/archive/search?include_archive=true", "", auth, 403, "detail")
	b.put(t, state, st.Object{"uid": "another-tenant"})
	b.request(t, "GET", "/memory/search", "", auth, 403, "uid_mismatch")
	b.put(t, state, st.Object{"grants": st.Object{"omi_chat": st.Object{"default_memory": false}}})
	b.request(t, "GET", "/memory/search", "", auth, 403, "missing_chat_default_memory_grant")
	b.put(t, "memory_control/global_read_gate", st.Object{"memory_reads_enabled": true, "kill_switch_active": true})
	b.request(t, "GET", "/memory/vector/search?query=x", "", auth, 403, "kill_switch_active")
	b.request(t, "GET", "/memory/search", "", auth, 403, "detail")
	if b.svc.calls != 0 {
		t.Fatal("queried before authorization")
	}
	b.svc.appErr = errors.New("unavailable")
	b.request(t, "GET", "/v1/agent/tools", "", auth, 200, "get_memories_tool")
	b.request(t, "POST", "/v1/agent/execute-tool", `{"tool_name":"external"}`, auth, 404, "not found")
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner, Class: apix.AuthFirebaseUser}})
	b.Mark(t, owner, st.Object{"wipe_status": "pending"})
	desc := "never"
	if _, err := b.store.Save(t.Context(), c, "", st.Change{Description: &desc}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
	for _, r := range st.Unit(st.Ports{}).Routes[:15] {
		b.request(t, r.Method, r.Pattern, "{}", auth, 403, "detail")
		b.request(t, r.Method, r.Pattern, "{}", "", 401, "detail")
	}
	b.request(t, "POST", "/v1/notification", `{"uid":"search-owner-12345","title":"x","body":"y"}`, apitest.TestAdminKey, 403, "detail")
	if len(b.svc.pushes) > 0 {
		t.Fatal("sent after deletion")
	}
}

func TestAdmin(t *testing.T) {
	b := open(t, nil)
	const path = "/v1/notification"
	const body = `{"uid":"target-user","title":"Hi","body":"Test","data":{"x":1}}`
	b.request(t, "POST", path, body, apitest.Bearer(owner), 403, "detail")
	b.request(t, "POST", path, "{}", apitest.TestAdminKey, 400, "uid is required")
	b.request(t, "POST", path, `{"uid":"target-user"}`, apitest.TestAdminKey, 422, "title")
	b.request(t, "POST", path, body, apitest.TestAdminKey, 200, "Ok")
	if len(b.svc.pushes) != 1 || b.svc.pushes[0].UID != "target-user" {
		t.Fatal("bad target")
	}
}

func TestIntegration(t *testing.T) {
	r := redistest.Open(t, os.Getenv)
	b := open(t, r)
	uid := redistest.Unique(t, "recipient")
	const path = "/v1/integrations/notification"
	const auth = "Bearer sk_test"
	body := `{"aid":"demo","uid":"` + uid + `","message":"Hello"}`
	b.request(t, "POST", path, body, "", 401, "Authorization")
	b.request(t, "POST", path, body, "Bearer bad", 403, "Invalid API key")
	b.request(t, "POST", path, body, auth, 403, "installed")
	key := "users:" + uid + ":enabled_plugins"
	if _, err := r.Do(t.Context(), "SADD", key, "demo"); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if _, err := r.Del(t.Context(), key, "rl:integration-notification:demo:"+uid+":2026-01-01-12"); err != nil {
			t.Error(err)
		}
	}()
	for range 10 {
		w := b.request(t, "POST", path, body, auth, 200, "Ok")
		if w.Header().Get("X-RateLimit-Limit") != "10" {
			t.Fatal(w.Header())
		}
	}
	w := b.request(t, "POST", path, body, auth, 429, "Maximum 10")
	if w.Header().Get("Retry-After") == "" || len(b.svc.chats) != 10 || b.svc.chats[0] != "[Demo]: Hello" || len(b.svc.pushes) != 10 || b.svc.pushes[0].Target != "main" {
		t.Fatal("dispatch or quota mismatch")
	}
	b.Mark(t, uid, st.Object{"wipe_status": "pending"})
	b.request(t, "POST", path, body, auth, 403, "detail")
}

func TestConcurrentReservations(t *testing.T) {
	r := redistest.Open(t, os.Getenv)
	b := open(t, r)
	uid := redistest.Unique(t, "concurrent")
	key := "users:" + uid + ":enabled_plugins"
	bucket := "rl:integration-notification:demo:" + uid + ":2026-01-01-12"
	if _, err := r.Do(t.Context(), "SADD", key, "demo"); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if _, err := r.Del(t.Context(), key, bucket); err != nil {
			t.Error(err)
		}
	}()
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid, Class: apix.AuthSignedToken, Scopes: []string{"demo"}}})
	const attempts = 21
	results := make(chan error, attempts)
	var wg sync.WaitGroup
	for range attempts {
		wg.Go(func() { _, err := b.store.Reserve(t.Context(), c, "demo"); results <- err })
	}
	wg.Wait()
	close(results)
	accepted := 0
	for err := range results {
		if err == nil {
			accepted++
			continue
		}
		if response, ok := errors.AsType[*apix.Error](err); !ok || response.Status != 429 {
			t.Fatal(err)
		}
	}
	value, ok, err := r.Get(t.Context(), bucket)
	if err != nil || !ok || value != "10" || accepted != 10 {
		t.Fatalf("accepted=%d stored=%q err=%v", accepted, value, err)
	}
}
