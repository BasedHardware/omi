package reviewworktailstore

import (
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestClaimAndSummaryReplay(t *testing.T) {
	f := live(t)
	candidate := f.call(t, "POST /v1/candidates", proposal, "first", 200)
	id := str(candidate["candidate_id"])
	const prepare = "POST /v1/candidates/from-conversation"
	const ref = `{"conversation_id":"conv","action_item_index":0,"expected_description":"call"}`
	f.seed(t, "conversations/conv", doc{"structured": doc{"action_items": []any{"call"}}})
	second := f.call(t, prepare, ref, "second", 200)
	if second["candidate_id"] != id || len(array(second["evidence_refs"])) != 2 {
		t.Fatal(second)
	}
	path := "candidate_resolution_claims/" + id
	f.seed(t, path, doc{"status": "active", "phase": "mutation_started", "lease_expires_at": f.store.clock.Now().Add(-time.Hour)})
	route := "POST /v1/candidates/" + id + "/accept"
	body := `{"summary_item":` + ref + `}`
	f.call(t, route, body, "", 409)
	if f.read(t, "candidates/"+id)["status"] != "pending" {
		t.Fatal("claim violated")
	}
	f.seed(t, path, doc{"status": "released"})
	receipt := f.call(t, route, body, "", 200)
	replay := f.call(t, prepare, ref, "third", 200)
	if replay["status"] != "accepted" || replay["result_task_id"] != receipt["task_id"] {
		t.Fatal(replay)
	}
}

func TestLateWorkerCannotCompleteReplacement(t *testing.T) {
	f := live(t)
	f.attention(t, "late")
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid, Class: apix.AuthFirebaseUser}, Unit: "reviewworktail", Method: "POST", Pattern: "/v1/attention-items/{item_id}/retry"})
	rev := "0:0:"
	id := hash("late:" + rev)
	path := "conversations/late/processing_retry_claims/" + id
	f.seed(t, path, doc{"operation_id": id + ":2", "state": "in_progress", "lease_expires_at": f.store.clock.Now().Add(time.Minute)})
	cl := claim{id: "late", job: RetryJob{"late", rev, id + ":1"}}
	if _, err := f.store.execute(t.Context(), call, cl); err != nil {
		t.Fatal(err)
	}
	if f.read(t, path)["state"] != "in_progress" || f.effects.retried.Load() != 0 {
		t.Fatal("stale worker ran")
	}
}

func TestFeatureGatesAndBodyBounds(t *testing.T) {
	f := live(t)
	f.call(t, "POST /v1/candidates", proposal, "", 422)
	f.call(t, "POST /v1/work-intents", `{"origin":"task","task_id":"a"}`, "   ", 400)
	f.call(t, "POST /v1/staged-tasks", `{"description":"`+strings.Repeat("a", 4097)+`"}`, "", 422)
	for _, body := range []string{`{"due":{"kind":"date","date":"2026-02-29","timezone":"UTC"}}`, `{"due_confidence":2}`, `{"owner":"bad"}`} {
		bad := strings.Replace(proposal, `"description":"call"`, `"description":"call",`+body[1:len(body)-1], 1)
		f.call(t, "POST /v1/candidates", bad, "k", 422)
	}
	unit, err := api.Unit(f.store, api.Config{})
	if err != nil {
		t.Fatal(err)
	}
	f.handler = apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	f.call(t, "GET /v1/review/items", "", "", 404)
	f.call(t, "POST /v1/candidates", proposal, "k", 404)
}

func TestSpecialJournal(t *testing.T) {
	f := live(t)
	f.seed(t, "review_changes/"+hash("transcript"), doc{"created_at": f.store.clock.Now(), "change": doc{"change_id": "transcript", "undone": false}, "transcript_overlay": true})
	out := f.call(t, "POST /v1/review/changes/transcript/undo", "", "", 200)
	if out["undone"] != true || obj(f.read(t, "review_changes/"+hash("transcript"))["change"])["undone"] != false {
		t.Fatal("special reversal must use the ledger exclusively")
	}
}
func TestOwnerSyncProjection(t *testing.T) {
	f := live(t)
	f.store.Ownership = true
	f.store.HomeToday = true
	f.seed(t, "conversations/represented", doc{"status": "merging", "created_at": f.store.clock.Now()})
	for n, cid := range []string{"represented", "other", "other"} {
		id := f.uid + string(rune('a'+n))
		if _, err := f.store.cache.Do(t.Context(), "ZADD", "pending_sync_jobs:"+f.uid, "1", id); err != nil {
			t.Fatal(err)
		}
		payload := `{"uid":"` + f.uid + `","status":"processing","recording_ids":["r"],"target_conversation_id":"` + cid + `","updated_at":1,"created_at":1}`
		if _, err := f.store.cache.Do(t.Context(), "SET", "sync_job:"+id, payload); err != nil {
			t.Fatal(err)
		}
	}
	out := f.call(t, "GET /v1/pending-work", "", "", 200)
	if out["home_processing_today"] != true || len(array(out["items"])) != 2 {
		t.Fatal(out)
	}
}
