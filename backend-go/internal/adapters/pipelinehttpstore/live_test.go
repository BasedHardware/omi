package pipelinehttpstore

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	batch  = "/v2/batch-pipeline/"
	v3     = "/v1/conversations-v3/"
	final  = "/v1/conversation-finalization-jobs/run"
	enrich = "/v2/enrichment/"
	user   = "/v1/conversations/"
)

type effects struct {
	calls, reads, wakes int
	result              pipelinehttp.Result
}

func (e *effects) Execute(_ context.Context, _ apix.Call, w work, _ pipelinehttp.Artifact) (pipelinehttp.Result, error) {
	e.calls++
	if w.Operation == "" {
		return pipelinehttp.Result{}, errors.New("no operation id")
	}
	return e.result, nil
}

func (e *effects) Read(_ context.Context, _ apix.Call, w work) (pipelinehttp.Artifact, error) {
	e.reads++
	return pipelinehttp.Artifact{URI: w.BlobURI}, nil
}

func (e *effects) Dispatch(context.Context, apix.Call, pipelinehttp.Wake) error {
	e.wakes++
	return nil
}

type fixture struct {
	db       docstoretest.Bench
	store    Store
	effects  *effects
	handlers map[string]apix.HandlerFunc
}

func open(t *testing.T) fixture {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	s := Store{DB: db.Store, Redis: redis, Clock: clock.Fixed{T: time.Unix(1700000000, 0)}, CursorKey: []byte("test-cursor")}
	e := &effects{result: pipelinehttp.Result{Outcome: "done", Reason: "processed"}}
	ports := pipelinehttp.Ports{Store: s, Executor: e, Dispatcher: e, Blobs: e, Stage: "dev", Recovery: true, Backfill: true, CommitWake: func(string) bool { return true }}
	handlers := map[string]apix.HandlerFunc{}
	for _, r := range pipelinehttp.Unit(ports).Routes {
		handlers[r.Pattern] = r.Handle
	}
	return fixture{db, s, e, handlers}
}

func (f fixture) put(t *testing.T, path string, data row) time.Time {
	t.Helper()
	wr, err := f.db.Raw.Doc(path).Set(t.Context(), data)
	if err != nil {
		t.Fatal(err)
	}
	return wr.UpdateTime
}

func service(t *testing.T) apix.Call {
	t.Helper()
	return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthInternalOIDC, Scopes: []string{"worker", "shadow", "recovery", "provider", "enrichment", "finalization", "sync"}}})
}

func (f fixture) request(t *testing.T, path string, b row, code int) row {
	t.Helper()
	c := service(t)
	if strings.HasPrefix(path, user) {
		c = apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "u"}})
	}
	body, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	out, err := f.handlers[path](t.Context(), c, apix.Input{Body: body, Path: func(string) string { return "c" }})
	if err != nil || out.Status != code {
		t.Fatalf("%s: %+v %v", path, out, err)
	}
	if out.Raw != nil {
		return row{"raw": string(out.Raw)}
	}
	data, ok := out.Body.(row)
	if !ok {
		t.Fatal(out)
	}
	return data
}

func TestLiveRoutes(t *testing.T) {
	f := open(t)
	key, wake := strings.Repeat("a", 64), strings.Repeat("b", 32)
	f.put(t, "batch_pipeline_dev_provider_stt_outbox/p", row{"owner_id": "u", "state": "open", "task_token": "w"})
	f.put(t, "sync_reprocess_outbox/"+key, row{"uid": "u", "task_token": wake})
	f.put(t, "conversation_finalization_jobs/j", row{"uid": "u", "conversation_id": "c", "dispatch_generation": 1, "status": "queued"})
	f.put(t, "users/u/conversations_v3_backfill_runs/r", row{"status": "planned", "partitions": []row{{"status": "pending"}}})
	rev := f.put(t, "users/u/conversations/c", row{"created_at": f.store.Clock.Now(), "status": "completed"})
	f.put(t, "users/u/action_items/a", row{"conversation_id": "c"})
	for id, state := range map[string]string{"r": "ready", "h": "leased", "f": "leased", "d": "dead", "q": "quarantined", "b": "dead", "k": "quarantined", "s": "ready", "x": "ready"} {
		m := row{"segment_id": id, "state": state, "owner_id": "u", "lease_until": 1700000100, "token": "t", "audio_uri": "gs://fixture/object", "duration_seconds": 1}
		if id == "b" {
			m["dead_letter_reason"] = "record_barrier_aged"
		}
		if id == "x" || id == "s" {
			state = "running"
			if id == "s" {
				state = "recovery_ready"
			}
			f.put(t, "batch_pipeline_dev_shadow_jobs/"+id, row{"shadow": true, "state": state, "projection_reserved_at": 1, "item": row{"owner_id": "u", "audio_uri": "gs://fixture/object"}})
			continue
		}
		if id == "d" {
			m["merge_pending"] = true
		}
		if id == "q" {
			m["quarantine_reason"] = "worker_failed"
			m["recovery_state"] = "held"
			m["token"] = ""
			m["lease_until"] = 0
			m["merge_pending"] = false
		}
		f.put(t, "batch_pipeline_dev_jobs/"+id, m)
	}
	cases := routeCases(key, wake, rev)
	if len(cases) != len(f.handlers) {
		t.Fatal("route count", len(cases))
	}
	for _, tc := range cases {
		t.Run(tc.path, func(t *testing.T) {
			f.effects.result = tc.result
			if f.effects.result.Outcome == "" {
				f.effects.result = pipelinehttp.Result{Outcome: "done", Reason: "processed"}
			}
			got := f.request(t, tc.path, tc.body, 200)
			raw, err := json.Marshal(got)
			if err != nil || !strings.Contains(string(raw), tc.want) {
				t.Fatal(string(raw), err)
			}
		})
	}
	if f.effects.reads != 2 || f.effects.wakes != 1 {
		t.Fatal(f.effects)
	}
}

type example struct {
	path   string
	body   row
	want   string
	result pipelinehttp.Result
}

func routeCases(key, wake string, rev time.Time) []example {
	segment := func(id string) row { return row{"segment_id": id, "stage": "dev"} }
	leases := row{"stage": "dev", "leases": []row{{"segment_id": "h", "token": "t"}}}
	normal := pipelinehttp.Result{}
	return []example{
		{batch + "pull", row{"stage": "dev", "limit": 1, "capacity": row{"observed_at": 1700000000, "available_slots": 1}}, `"attempt":1`, normal},
		{batch + "heartbeat", leases, `"accepted":["h"]`, normal},
		{batch + "authorize-compute", leases, `"allowed":["h"]`, normal},
		{batch + "complete", row{"stage": "dev", "token": "t", "result": row{"segment_id": "h", "result_uri": "fixture"}}, `"accepted":true`, normal},
		{batch + "fail", row{"stage": "dev", "segment_id": "f", "token": "t"}, `"accepted":true`, normal},
		{batch + "redrive-dead", segment("d"), `"accepted":true`, normal},
		{batch + "requeue-quarantined", segment("q"), `"accepted":true`, normal},
		{batch + "requeue-record", segment("b"), `"accepted":true`, normal},
		{batch + "recover-quarantine", segment("k"), "recovered", pipelinehttp.Result{Outcome: "recovered"}},
		{batch + "shadow-recover", segment("s"), "held", pipelinehttp.Result{Outcome: "held"}},
		{batch + "shadow-project", row{"stage": "dev", "segment_id": "x", "payload": row{}}, "projected", pipelinehttp.Result{Outcome: "projected", Projection: row{"status": "projected"}}},
		{batch + "commit-wake", row{"stage": "dev", "owner_ids": []string{"u", "u", ""}}, `"accepted":1`, normal},
		{batch + "reconcile", row{"stage": "dev"}, "reconciled", normal},
		{batch + "metrics", nil, "metric 1", pipelinehttp.Result{Outcome: "ok", Metrics: []byte("metric 1")}},
		{batch + "provider-stt/run", row{"kind": "provider_stt", "row_id": "p", "wake_token": "w"}, "processed", normal},
		{enrich + "run", row{"kind": "enrichment", "key": key, "task_token": wake}, "processed", normal},
		{enrich + "sweep", nil, "swept", normal},
		{final, row{"job_id": "j", "dispatch_generation": 1}, "done", normal},
		{user + "{conversation_id}/mutations", row{"client_mutation_id": "a", "base_revision": rev, "operation": row{"type": "set_starred", "starred": true}}, `"starred":true`, normal},
		{user + "task-presence", row{"conversation_ids": []string{"c", "c"}}, `"c":true`, normal},
		{user + "with-tasks/page", row{}, `"id":"c"`, normal},
		{v3 + "reconcile", row{"uid": "u", "stage": "summary", "cid": "c"}, `"outcome":"done"`, normal},
		{v3 + "memory", row{"uid": "u"}, "done", normal},
		{v3 + "sweep", nil, "backfill_started", normal},
		{v3 + "backfill", row{"uid": "u", "run_id": "r", "partition": 0}, "done", normal},
		{v3 + "legacy-users", nil, "active_legacy_users", pipelinehttp.Result{Outcome: "ok", Projection: row{"active_legacy_users": 1}}},
	}
}
