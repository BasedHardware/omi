package reviewworktailstore

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type recorder struct{ resolved, corrected, retried, scheduled, indexed, completed atomic.Int32 }

func (*recorder) ReverseJournal(_ context.Context, _ apix.Call, r Reversal) (api.Document, error) {
	return doc{"change_id": r.ChangeID, "undone": r.Undo}, nil
}

func (*recorder) Speakers(context.Context, apix.Call) ([]Offer, error) { return []Offer{}, nil }

func (*recorder) Facts(context.Context, apix.Call, string) (Facts, error) { return Facts{}, nil }

func (r *recorder) Resolve(context.Context, apix.Call, Decision) (bool, error) {
	r.resolved.Add(1)
	return true, nil
}

func (r *recorder) Correct(context.Context, apix.Call, string, string, string) error {
	r.corrected.Add(1)
	return nil
}

func (r *recorder) Reprocess(context.Context, apix.Call, RetryJob) (bool, error) {
	r.retried.Add(1)
	return true, nil
}

func (r *recorder) Schedule(context.Context, apix.Call, string, int64) error {
	r.scheduled.Add(1)
	return nil
}

func (r *recorder) RefreshIndex(context.Context, apix.Call, string) error {
	r.indexed.Add(1)
	return nil
}

func (r *recorder) CompleteTask(context.Context, apix.Call, string) error {
	r.completed.Add(1)
	return nil
}

type fixture struct {
	bench   docstoretest.Bench
	uid     string
	store   *Store
	effects *recorder
	handler http.Handler
}

func live(t *testing.T) *fixture {
	t.Helper()
	cache := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	effects := &recorder{}
	store, err := New(bench.Store, cache, clock.Fixed{T: time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC)}, strings.Repeat("a", 64), effects, effects)
	if err != nil {
		t.Fatal(err)
	}
	store.Dream = true
	unit, err := api.Unit(store, api.Config{Review: true, OpenLoops: true, Candidates: true})
	if err != nil {
		t.Fatal(err)
	}
	if len(unit.Routes) != 26 {
		t.Fatal(len(unit.Routes))
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return &fixture{bench, redistest.Unique(t, "owner"), store, effects, kit.Handler()}
}

func (f *fixture) seed(t *testing.T, path string, d doc) {
	t.Helper()
	if _, err := f.bench.Raw.Doc("users/"+f.uid+"/"+path).Set(t.Context(), d); err != nil {
		t.Fatal(err)
	}
}

func (f *fixture) read(t *testing.T, path string) doc {
	t.Helper()
	snapshot, err := f.bench.Raw.Doc("users/" + f.uid + "/" + path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snapshot.Data()
}

func (f *fixture) send(ctx context.Context, uid, route, body, key string) *httptest.ResponseRecorder {
	method, path, _ := strings.Cut(route, " ")
	r := httptest.NewRequestWithContext(ctx, method, path, strings.NewReader(body))
	if uid != "" {
		r.Header.Set("Authorization", apitest.Bearer(uid))
	}
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("Idempotency-Key", key)
	r.Header.Set("X-Account-Generation", "0")
	w := httptest.NewRecorder()
	f.handler.ServeHTTP(w, r)
	return w
}

func (f *fixture) call(t *testing.T, route, body, key string, status int) doc {
	t.Helper()
	w := f.send(t.Context(), f.uid, route, body, key)
	if w.Code != status {
		t.Fatalf("%s got %d, want %d: %s", route, w.Code, status, w.Body.String())
	}
	var out doc
	if status == 204 {
		if w.Body.Len() != 0 {
			t.Fatal("unexpected body")
		}
		return doc{}
	}
	if err := json.Unmarshal(w.Body.Bytes(), &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestTenantFences(t *testing.T) {
	f := live(t)
	f.seed(t, "workstreams/ws", doc{"workstream_id": "ws", "title": "private"})
	if w := f.send(t.Context(), "", "GET /v1/workstreams/ws", "", ""); w.Code != 401 {
		t.Fatal(w.Code)
	}
	if w := f.send(t.Context(), "other-owner", "GET /v1/workstreams/ws", "", ""); w.Code != 404 {
		t.Fatal(w.Code)
	}
	f.seed(t, "task_intelligence_control/state", doc{"account_generation": 1})
	f.call(t, "POST /v1/work-intents", `{"origin":"task","task_id":"a"}`, "k", 409)
	f.call(t, "POST /v1/candidates/integrations/drain", "", "", 409)
	f.bench.Mark(t, f.uid, doc{"wipe_status": "deleting"})
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid, Class: apix.AuthFirebaseUser}, Unit: "reviewworktail", Method: "POST", Pattern: "/v1/staged-tasks"})
	if _, err := f.store.Staged(t.Context(), call, request{Op: api.Stage, Body: doc{"description": "denied"}}); err == nil {
		t.Fatal("deletion fence bypassed")
	}
	f.call(t, "POST /v1/staged-tasks", `{"description":"denied"}`, "", 503)
}

func TestStaging(t *testing.T) {
	f := live(t)
	const create = "POST /v1/staged-tasks"
	const body = `{"description":"send invoices","category":"work","relevance_score":9}`
	a := f.call(t, create, body, "", 200)
	id := str(a["id"])
	if id == "" || f.call(t, create, body, "", 200)["id"] != id {
		t.Fatal(a)
	}
	f.seed(t, "staged_tasks/old", doc{"description": "older", "completed": false})
	f.call(t, "PATCH /v1/staged-tasks/batch-scores", `{"scores":[{"id":"old","relevance_score":1}]}`, "", 200)
	first := f.call(t, "POST /v1/staged-tasks/promote", "", "", 200)
	if obj(first["promoted_task"])["description"] != "older" || f.bench.Exists(t, "users/"+f.uid+"/staged_tasks/old") {
		t.Fatal(first)
	}
	route := "POST /v1/staged-tasks/" + id + "/promote"
	promoted := f.call(t, route, "", "", 200)
	if digest(promoted) != digest(f.call(t, route, "", "", 200)) {
		t.Fatal("promotion replay changed")
	}
	f.call(t, "DELETE /v1/staged-tasks/missing", "", "", 200)
	f.seed(t, "staged_tasks/other", doc{"description": "delete me"})
	f.call(t, "DELETE /v1/staged-tasks/other", "", "", 200)
	f.call(t, create, `{"description":"clear me"}`, "", 200)
	if num(f.call(t, "DELETE /v1/staged-tasks", "", "", 200)["deleted_count"]) != 1 {
		t.Fatal("bad clear count")
	}
	if f.call(t, "POST /v1/staged-tasks/promote", "", "", 200)["promoted"] != false {
		t.Fatal("pending items")
	}
	if _, ok, err := f.store.cache.Get(t.Context(), "fsr:s5:candidates:version:"+f.uid); err != nil || !ok {
		t.Fatal("cache version missing", err)
	}
}

const proposal = `{"subject_kind":"task","proposed_action":"create","task_change":{"description":"call"},"capture_confidence":0.9,"ownership_confidence":1,"source_surface":"test","evidence_refs":[{"id":"a","kind":"external","scope":"canonical"}]}`

func TestCandidateLifecycle(t *testing.T) {
	f := live(t)
	d := f.call(t, "POST /v1/candidates", proposal, "k", 200)
	f.call(t, "POST /v1/candidates", strings.Replace(proposal, "call", "mail", 1), "k", 422)
	route := "POST /v1/candidates/" + str(d["candidate_id"]) + "/accept"
	if f.call(t, route, "", "", 200)["newly_resolved"] != true || f.call(t, route, "", "", 200)["newly_resolved"] != false {
		t.Fatal("unstable acceptance")
	}
	f.call(t, "POST /v1/candidates/integrations/drain?limit=0", "", "", 422)
	for _, n := range []int64{1, 0} {
		if num(f.call(t, "POST /v1/candidates/integrations/drain", "", "", 200)["scheduled"]) != n {
			t.Fatal("dispatch count")
		}
	}
	if f.effects.scheduled.Load() != 1 {
		t.Fatal("duplicate integration")
	}
	f.seed(t, "conversations/c", doc{"structured": doc{"action_items": []any{"write"}}})
	ref := `{"conversation_id":"c","action_item_index":0,"expected_description":"write"}`
	f.call(t, "POST /v1/candidates/from-conversation", strings.Replace(ref, "write", "stale", 1), "summary", 409)
	f.call(t, "POST /v1/candidates/from-conversation", ref, "k", 409)
	prepared := f.call(t, "POST /v1/candidates/from-conversation", ref, "summary", 200)
	receipt := f.call(t, "POST /v1/candidates/"+str(prepared["candidate_id"])+"/accept", `{"summary_item":`+ref+`}`, "", 200)
	items := array(obj(f.read(t, "conversations/c")["structured"])["action_items"])
	if obj(items[0])["target_task_id"] != receipt["task_id"] {
		t.Fatal(items)
	}
}

func TestWorkflows(t *testing.T) {
	f := live(t)
	f.seed(t, "goals/g", doc{"status": "active"})
	f.seed(t, "action_items/t", doc{"id": "t", "description": "work"})
	body := `{"links":[{"task_id":"t","goal_id":"g"},{"task_id":"missing","goal_id":"g"}]}`
	route := "POST /v1/workflow-migrations/task-goal-links"
	d := f.call(t, route, body, "links", 200)
	if num(d["imported"]) != 1 || num(d["failed"]) != 1 || digest(d) != digest(f.call(t, route, body, "links", 200)) {
		t.Fatal(d)
	}
	f.call(t, route, `{"links":[]}`, "links", 409)
	const intent = "POST /v1/work-intents"
	const task = `{"origin":"task","task_id":"t"}`
	receipt := f.call(t, intent, task, "task", 200)
	if receipt["newly_created"] != true || digest(receipt) != digest(f.call(t, intent, task, "task", 200)) {
		t.Fatal(receipt)
	}
	if f.call(t, intent, task, "next", 200)["newly_created"] != false {
		t.Fatal("duplicate workstream")
	}
	f.call(t, intent, `{"origin":"task","task_id":"other"}`, "task", 409)
	detail := f.call(t, "GET /v1/workstreams/"+str(receipt["workstream_id"]), "", "", 200)
	if len(array(detail["tasks"])) != 1 || len(array(detail["recent_events"])) != 1 || f.effects.indexed.Load() != 3 {
		t.Fatal(detail)
	}
	f.call(t, intent, `{"origin":"goal","goal_id":"g","title":"Plan","objective":"ship","anchor_task_description":"start"}`, "goal", 200)
}
