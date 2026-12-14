package pipelinehttpstore

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func tenant(t *testing.T) apix.Call {
	t.Helper()
	return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "u"}})
}

func TestReceipts(t *testing.T) {
	f := open(t)
	path := "users/u/conversations/c"
	base := f.put(t, path, row{"structured": row{"title": "old", "overview": "preserved"}})
	m := pipelinehttp.Mutation{ID: "one", ConversationID: "c", Base: base, Operation: row{"type": "set_title", "title": "New 🌊"}}
	apply := func(m pipelinehttp.Mutation) row {
		r, err := f.store.Mutate(t.Context(), tenant(t), m)
		if err != nil {
			t.Fatal(err)
		}
		return r
	}
	first := apply(m)
	doc, err := f.db.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if as[row](first["conversation"])["revision"] != doc.UpdateTime || as[row](doc.Data()["structured"])["overview"] != "preserved" {
		t.Fatal(first, doc.UpdateTime)
	}
	stale := m
	stale.ID = "two"
	conflict := apply(stale)
	if conflict["code"] != "base_revision_mismatch" {
		t.Fatal(conflict)
	}
	noop := m
	noop.ID = "three"
	noop.Base = doc.UpdateTime
	if as[row](apply(noop)["conversation"])["revision"] != doc.UpdateTime {
		t.Fatal("noop revision advanced")
	}
	changed := m
	changed.Operation = row{"type": "set_starred", "starred": true}
	if apply(changed)["code"] != "mutation_id_reused" {
		t.Fatal("allowed ID reuse")
	}
	f.put(t, path, row{"is_locked": true})
	for _, pair := range [][2]row{{first, apply(m)}, {conflict, apply(stale)}} {
		left, e := json.Marshal(pair[0])
		if e != nil {
			t.Fatal(e)
		}
		right, e := json.Marshal(pair[1])
		if e != nil || string(left) != string(right) {
			t.Fatal(e, pair)
		}
	}
	m.ID = "four"
	if _, err = f.store.Mutate(t.Context(), tenant(t), m); !errors.Is(err, pipelinehttp.ErrLocked) {
		t.Fatal(err)
	}
	f.db.Mark(t, "u", row{"wipe_status": "pending"})
	if _, err = f.store.Mutate(t.Context(), tenant(t), noop); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
}

func TestPresenceAndCursor(t *testing.T) {
	f := open(t)
	for _, id := range []string{"a", "b", "locked", "gone", "deleted-task"} {
		f.put(t, "users/u/conversations/"+id, row{"created_at": f.store.Clock.Now(), "status": "completed", "is_locked": id == "locked", "deleted": id == "gone", "transcript_segments": "private", "live_summary": "private"})
		f.put(t, "users/u/action_items/"+id, row{"conversation_id": id, "deleted": id == "deleted-task"})
	}
	got := f.request(t, user+"task-presence", row{"conversation_ids": []string{"a", "missing", "locked", "gone", "deleted-task"}}, 200)
	presence := as[map[string]bool](got["presence"])
	if len(presence) != 5 || !presence["a"] || presence["missing"] || presence["locked"] || presence["gone"] || presence["deleted-task"] {
		t.Fatal(got)
	}
	p := user + "with-tasks/page"
	first := f.request(t, p, row{"limit": 1}, 200)
	cursor := text(first["next_cursor"])
	items := as[[]row](first["items"])
	if cursor == "" || len(items) != 1 || items[0]["id"] != "b" || items[0]["transcript_segments"] != nil || items[0]["live_summary"] != nil {
		t.Fatal(first)
	}
	next := f.request(t, p, row{"limit": 1, "cursor": cursor}, 200)
	if rows := as[[]row](next["items"]); len(rows) != 1 || rows[0]["id"] != "a" || next["next_cursor"] != nil {
		t.Fatal(next)
	}
	f.request(t, p, row{"limit": 2, "cursor": cursor}, 400)
	f.request(t, p, row{"limit": 1, "cursor": "bad" + cursor}, 400)
}

func TestOutboxFence(t *testing.T) {
	f := open(t)
	key, wake := strings.Repeat("a", 64), strings.Repeat("b", 32)
	path := "sync_reprocess_outbox/" + key
	f.put(t, path, row{"uid": "u", "task_token": wake})
	w := work{ID: key, Token: wake, Stage: "dev", Kind: "enrichment", Action: enrich + "run"}
	cl, err := f.store.Claim(t.Context(), service(t), w)
	if err != nil || cl.Stop != "" {
		t.Fatal(cl, err)
	}
	req := row{"key": key, "task_token": wake, "kind": "enrichment"}
	if f.request(t, enrich+"run", req, 200)["status"] != "busy" {
		t.Fatal("duplicate ran")
	}
	f.put(t, path, row{"uid": "u", "task_token": "new", "owner": "successor", "lease_until": 1700000600})
	stop, err := f.store.Finish(t.Context(), service(t), cl.Work, pipelinehttp.Result{Outcome: "done"})
	if err != nil || stop != "stale" {
		t.Fatal(stop, err)
	}
	if f.request(t, enrich+"run", req, 200)["status"] != "stale" || f.effects.calls != 0 {
		t.Fatal("stale wake ran")
	}
	f.put(t, path, row{"uid": "u", "task_token": wake})
	f.request(t, enrich+"run", req, 200)
	if f.request(t, enrich+"run", req, 200)["status"] != "stale" || f.effects.calls != 1 {
		t.Fatal("redelivery ran")
	}
}

func TestFinalizationFences(t *testing.T) {
	f := open(t)
	path := "conversation_finalization_jobs/job"
	req := row{"job_id": "job", "dispatch_generation": 2}
	job := row{"uid": "u", "conversation_id": "c", "status": "queued", "dispatch_generation": 1}
	f.put(t, path, job)
	if f.request(t, final, req, 200)["reason"] != "stale_generation" {
		t.Fatal("accepted stale generation")
	}
	job["dispatch_generation"] = 2
	job["finalization_engine"] = "go"
	job["finalization_owner_epoch"] = 1
	f.put(t, path, job)
	if f.request(t, final, req, 200)["reason"] != "finalization_owned_elsewhere" {
		t.Fatal("claimed workerd row")
	}
	job["finalization_engine"] = "python"
	f.put(t, path, job)
	w := work{Action: final, Stage: "dev", Kind: "finalize", Generation: 2, ID: "job"}
	cl, err := f.store.Claim(t.Context(), service(t), w)
	if err != nil || cl.Stop != "" {
		t.Fatal(cl, err)
	}
	if f.request(t, final, req, 409)["status"] != "locked" {
		t.Fatal("missing Redis lock")
	}
	job["status"] = "leased"
	job["lease_epoch"] = 2
	job["lease_expires_at"] = 1700000100
	f.put(t, path, job)
	stop, err := f.store.Finish(t.Context(), service(t), cl.Work, pipelinehttp.Result{Outcome: "done"})
	if err != nil || stop != "completion_conflict" {
		t.Fatal(stop, err)
	}
	f.request(t, final, req, 409)
	job["status"] = "queued"
	f.put(t, path, job)
	f.request(t, final, req, 200)
	if f.request(t, final, req, 200)["status"] != "acked" || f.effects.calls != 1 {
		t.Fatal("finalization replay")
	}
}

func TestDeletionDuringDelivery(t *testing.T) {
	f := open(t)
	path := "batch_pipeline_dev_provider_stt_outbox/x"
	f.put(t, path, row{"owner_id": "u", "task_token": "w", "state": "open"})
	w := work{ID: "x", Kind: "provider_stt", Stage: "dev", Action: batch + "provider-stt/run", Token: "w"}
	cl, err := f.store.Claim(t.Context(), service(t), w)
	if err != nil || cl.Stop != "" {
		t.Fatal(cl, err)
	}
	f.db.Mark(t, "u", row{"wipe_status": "pending"})
	if _, err = f.store.Finish(t.Context(), service(t), cl.Work, pipelinehttp.Result{Outcome: "done"}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
	doc, err := f.db.Raw.Doc(path).Get(t.Context())
	if err != nil || doc.Data()["state"] != "open" {
		t.Fatal(err)
	}
	f.request(t, w.Action, row{"kind": w.Kind, "row_id": "x", "wake_token": "w"}, 409)
	f.request(t, v3+"memory", row{"uid": "u"}, 409)
	f.put(t, "batch_pipeline_dev_jobs/x", row{"owner_id": "u", "state": "leased", "token": "t", "lease_until": 1700000100})
	if f.request(t, batch+"fail", row{"stage": "dev", "segment_id": "x", "token": "t"}, 200)["accepted"] != false || f.effects.calls != 0 {
		t.Fatal("deleting owner accepted")
	}
}

func TestCompleteFence(t *testing.T) {
	f := open(t)
	path := "batch_pipeline_dev_jobs/x"
	m := row{"owner_id": "u", "state": "leased", "token": "t", "lease_until": 1700000100, "requires_compute_admission": true}
	f.put(t, path, m)
	result := row{"segment_id": "x", "result_uri": "ref"}
	req := row{"stage": "dev", "token": "t", "result": result}
	check := func(ok bool) {
		if f.request(t, batch+"complete", req, 200)["accepted"] != ok {
			t.Fatal(req)
		}
	}
	check(false)
	m["compute_admission_token"] = "t"
	f.put(t, path, m)
	check(true)
	check(true)
	result["result_uri"] = "other"
	check(false)
}

func TestRetryPolicies(t *testing.T) {
	f := open(t)
	f.effects.result = pipelinehttp.Result{Outcome: "busy"}
	f.request(t, v3+"reconcile", row{"uid": "u"}, 200)
	f.request(t, v3+"reconcile", row{"uid": "u", "lane": "user"}, 409)
	f.effects.result = pipelinehttp.Result{Outcome: "claim"}
	f.request(t, v3+"memory", row{"uid": "u"}, 503)
	f.effects.result = pipelinehttp.Result{Outcome: "retry", Reason: "dependency_warming"}
	f.request(t, v3+"reconcile", row{"uid": "u"}, 409)
	f.put(t, "conversation_finalization_jobs/j", row{"uid": "u", "status": "queued", "conversation_id": "c", "attempt_count": 4})
	if f.request(t, final, row{"job_id": "j", "dispatch_generation": 1}, 200)["status"] != "dead_letter" {
		t.Fatal("exhausted delivery")
	}
}
