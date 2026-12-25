package convwritestore

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type stub struct {
	outcome string
	effects []string
	last    request
	ids     []string
	fail    bool
}

func (p *stub) Mirror(_ context.Context, _ apix.Call, r request, ids []string) error {
	p.effects = append(p.effects, r.Action)
	p.last = r
	p.ids = ids
	return nil
}

func (p *stub) Merge(_ context.Context, _ apix.Call, ids []string, versions []time.Time, reprocess bool) (string, error) {
	if len(ids) != len(versions) || versions[0].IsZero() {
		return "", errors.New("missing version")
	}
	p.ids = ids
	p.last.Flag = reprocess
	if p.fail {
		return "", nil
	}
	return "target", nil
}

func (p *stub) Reprocess(_ context.Context, _ apix.Call, r request, _ time.Time) (apix.Output, error) {
	p.last = r
	return apix.Output{Body: row{"id": r.ID}}, nil
}

func (p *stub) ShareEmail(_ context.Context, _ apix.Call, _ string, ids []string, _ time.Time) ([]string, error) {
	p.ids = ids
	return ids, nil
}

func (p *stub) Calendar(_ context.Context, _ apix.Call, r request, start, end time.Time) (row, error) {
	if r.Action == "auto" && (start.IsZero() || end.IsZero()) {
		return nil, errors.New("missing time")
	}
	return row{"event_id": "matched", "title": "Meeting"}, nil
}

func (p *stub) Arm(tx *docstore.Tx, uid, id string, cascade bool, _ row) (string, error) {
	path, err := docstore.Doc("users", uid, "test_obligations", id)
	if err != nil {
		return "", err
	}
	return p.outcome, tx.Set(path, row{"cascade": cascade})
}

func (p *stub) Purge(_ context.Context, _ apix.Call, plan convwrite.PurgePlan) error {
	if !plan.DeleteFrames || !plan.DeleteEvidence || !plan.DeleteConversationVectors || !plan.DeleteChunkVectors {
		return errors.New("missing cleanup")
	}
	p.effects = append(p.effects, "frames", "conversation-vectors")
	if plan.ScheduleAudio && plan.RetractMemories && plan.CancelTasks && plan.DeleteTaskVectors {
		p.effects = append(p.effects, "gcs-audio", "task-vectors")
	}
	if p.fail {
		return errors.New("purge failed")
	}
	return nil
}

type fixture struct {
	bench docstoretest.Bench
	ports *stub
	h     http.Handler
	store Store
}

func open(t *testing.T, cache convwrite.Cache) fixture {
	t.Helper()
	b := docstoretest.Open(t)
	ports := &stub{outcome: "tombstoned"}
	store := Store{DB: b.Store, Clock: clock.Fixed{T: time.Unix(1700000000, 0)}, Codec: crypt.New(strings.Repeat("k", 32)), Jobs: ports, Effects: ports, Erase: ports, Cache: cache}
	kit := apitest.Open(t, convwrite.Unit(store), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return fixture{b, ports, kit.Handler(), store}
}

func (f fixture) seed(t *testing.T, id string, fields row) {
	t.Helper()
	m := row{"id": id, "created_at": time.Unix(100, 0), "status": "completed", "structured": row{"title": "old", "overview": "note", "sections": []any{row{"source_segment_ids": []string{"a", "b"}}}, "events": []any{row{"created": false}}, "action_items": []any{row{"description": "task", "target_task_id": "task-id"}, row{"description": "task"}}},
		"transcript_segments": []any{row{"id": "a", "start": 0, "end": 1, "speaker_id": 1, "text": "one"}, row{"id": "b", "start": 1, "end": 3, "speaker_id": 1, "text": "two"}, row{"id": "c", "start": 4, "end": 5, "speaker_id": 2, "text": "three"}}}
	maps.Copy(m, fields)
	if _, err := f.bench.Raw.Doc("users/owner/conversations/"+id).Set(t.Context(), m); err != nil {
		t.Fatal(err)
	}
}

func (f fixture) read(t *testing.T, id string) row {
	t.Helper()
	d, err := f.bench.Raw.Doc("users/owner/conversations/" + id).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return d.Data()
}

func (f fixture) send(t *testing.T, method, path, body string, status int) row {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, "/v1/conversations/"+path, strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", apitest.Bearer("owner"))
	w := httptest.NewRecorder()
	f.h.ServeHTTP(w, req)
	if w.Code != status {
		t.Fatalf("%s %s expected %d got %d %s", method, path, status, w.Code, w.Body)
	}
	if status == 204 {
		if w.Body.Len() != 0 {
			t.Fatal("204 with body")
		}
		return row{"outcome": w.Header().Get("X-Omi-Delete-Outcome")}
	}
	var out row
	if err := json.Unmarshal(w.Body.Bytes(), &out); err != nil {
		t.Fatal(err)
	}
	return out
}

// Exercise adapter operations whose HTTP routes belong to conversationwrites.
func (f fixture) metadata(t *testing.T, r request, want int) row {
	t.Helper()
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner", Class: apix.AuthFirebaseUser}})
	out, err := f.store.Execute(ctx, call, r)
	if err != nil {
		if refusal, ok := errors.AsType[*apix.Error](err); !ok || refusal.Status != want {
			t.Fatalf("%s: %v, want %d", r.Action, err, want)
		}
		return nil
	}
	if want != 200 {
		t.Fatalf("%s succeeded, want %d", r.Action, want)
	}
	return obj(out.Body)
}

func TestMetadata(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", row{"summary_due_at": "soon", "apps_results": []any{row{"app_id": "app", "content": "before"}}})
	out := f.metadata(t, request{ID: "id", Action: "title", Text: "new title"}, 200)
	m := f.read(t, "id")
	if out["status"] != "Ok" || obj(out["conversation"])["user_title"] != nil || m["user_title"] != "new title" || m["summary_due_at"] != nil || obj(m["structured"])["overview"] != "note" {
		t.Fatal(out, m)
	}
	out = f.metadata(t, request{ID: "id", Action: "starred", Flag: true}, 200)
	if obj(out["conversation"])["starred"] != true || f.read(t, "id")["starred"] != true {
		t.Fatal(out)
	}
	f.metadata(t, request{ID: "id", Action: "summary", AppID: new("app"), Text: "after"}, 200)
	if obj(list(f.read(t, "id")["apps_results"])[0])["content"] != "after" {
		t.Fatal("app summary")
	}
	f.metadata(t, request{ID: "id", Action: "summary", Text: "updated"}, 200)
	m = f.read(t, "id")
	s := obj(m["structured"])
	if s["overview"] != "updated" || s["sections"] != nil || s["title"] != "new title" || m["user_overview"] != "updated" {
		t.Fatal(m)
	}
	f.metadata(t, request{ID: "id", Action: "summary", Text: " "}, 200)
	if m = f.read(t, "id"); m["user_overview"] != nil {
		t.Fatal("clearing the text must hand the overview back", m)
	}
	f.metadata(t, request{ID: "id", Action: "summary", AppID: new("absent"), Text: "x"}, 404)
	f.seed(t, "id", row{"apps_results": []any{row{"app_id": "app"}, row{"app_id": "app"}}})
	f.metadata(t, request{ID: "id", Action: "summary", AppID: new("app"), Text: "x"}, 409)
}

func TestStructured(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", nil)
	f.metadata(t, request{ID: "id", Action: "events", Indices: []int{-1, 0, 3}, Values: []bool{false, true, false}}, 200)
	f.send(t, "PATCH", "id/action-items", `{"items_idx":[0],"values":[true]}`, 200)
	m := f.read(t, "id")
	s := obj(m["structured"])
	item := obj(list(s["action_items"])[0])
	if obj(list(s["events"])[0])["created"] != true || item["completed"] != true || item["created_at"] != m["created_at"] || item["completed_at"] == nil || f.ports.ids[0] != "task-id" || m["user_events_revision"] == nil {
		t.Fatal(m)
	}
	f.send(t, "PATCH", "id/action-items", `{"items_idx":[0],"values":[false]}`, 200)
	f.send(t, "PATCH", "id/action-items/ignored", `{"old_description":"task","description":"new"}`, 200)
	f.send(t, "PATCH", "id/action-items/0", `{"old_description":"absent","description":"new"}`, 404)
	f.send(t, "DELETE", "id/action-items", `{"description":"task","completed":true}`, 200)
	items := list(obj(f.read(t, "id")["structured"])["action_items"])
	if len(items) != 1 || obj(items[0])["description"] != "new" || obj(items[0])["completed_at"] != nil {
		t.Fatal(items)
	}
}

func TestEqualTasksAreEditedOneAtATime(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", row{"structured": row{"action_items": []any{
		row{"description": "call", "completed": false, "target_task_id": "open"},
		row{"description": "call", "completed": true, "target_task_id": "done"},
		row{"description": "call", "completed": false, "target_task_id": "later"},
	}}})
	words := func() (out []string) {
		for _, v := range list(obj(f.read(t, "id")["structured"])["action_items"]) {
			out = append(out, str(obj(v)["target_task_id"])+":"+str(obj(v)["description"]))
		}
		return out
	}
	f.send(t, "PATCH", "id/action-items/2", `{"old_description":"call","description":"call at noon"}`, 200)
	if got := words(); !slices.Equal(got, []string{"open:call", "done:call", "later:call at noon"}) || !slices.Equal(f.ports.ids, []string{"later"}) {
		t.Fatal(got, f.ports.ids)
	}
	f.send(t, "DELETE", "id/action-items", `{"description":"call","completed":true}`, 200)
	if got := words(); !slices.Equal(got, []string{"open:call", "later:call at noon"}) || !slices.Equal(f.ports.ids, []string{"done"}) {
		t.Fatal(got, f.ports.ids)
	}
}

func TestVisibility(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	f := open(t, Redis{Client: client})
	id := redistest.Unique(t, "conv")
	key := "memories-visibility:" + id
	f.seed(t, id, nil)
	for _, value := range []string{"shared", "public", "private"} {
		f.metadata(t, request{ID: id, Action: "visibility", Value: value}, 200)
		m := f.read(t, id)
		owner, ok, err := client.Get(t.Context(), key)
		if err != nil {
			t.Fatal(err)
		}
		ids, err := client.SMembers(t.Context(), "public-memories")
		if err != nil {
			t.Fatal(err)
		}
		visible := value != "private"
		if visible {
			ttl, exists, expires, ttlErr := client.TTL(t.Context(), key)
			if ttlErr != nil || !exists || !expires || ttl > 24*time.Hour || ttl < 23*time.Hour {
				t.Fatal(ttl, ttlErr)
			}
		}
		_, hasOwner := m["owner_uid"]
		if ok != visible || slices.Contains(ids, id) != visible || m["visibility"] != value || hasOwner != visible || visible && (owner != "owner" || m["owner_uid"] != owner) {
			t.Fatal(m, owner, ids)
		}
	}
}
