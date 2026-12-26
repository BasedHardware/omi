package pipelinehttpstore

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestNamedTaskAndBackfill(t *testing.T) {
	f := open(t)
	w := work{Action: v3 + "reconcile", Owner: "u", TaskName: "one"}
	claimWork := func(w work, stop string) work {
		cl, err := f.store.Claim(t.Context(), service(t), w)
		if err != nil || cl.Stop != stop {
			t.Fatal(err, cl)
		}
		return cl.Work
	}
	finish := func(w work, outcome string) {
		stop, err := f.store.Finish(t.Context(), service(t), w, pipelinehttp.Result{Outcome: outcome})
		if err != nil || stop != "" {
			t.Fatal(stop, err)
		}
	}
	first := claimWork(w, "")
	claimWork(w, "task_locked")
	finish(first, "busy")
	second := claimWork(w, "")
	if second.Lock == first.Lock || second.Operation != first.Operation {
		t.Fatal("execution identity drift")
	}
	finish(second, "planned")
	claimWork(w, "planned")
	w = work{Action: v3 + "backfill", Owner: "u", RunID: "r", Phase: "derive"}
	claimWork(w, "unknown_run")
	path := "users/u/conversations_v3_backfill_runs/r"
	f.put(t, path, row{"status": "planned", "partitions": []row{{"status": "pending"}}})
	first = claimWork(w, "")
	claimWork(w, "task_locked")
	finish(first, "committed")
	claimWork(w, "committed")
}

func TestConcurrentMutation(t *testing.T) {
	f := open(t)
	base := f.put(t, "users/u/conversations/c", row{"starred": false})
	m := pipelinehttp.Mutation{ID: "m1", ConversationID: "c", Base: base, Operation: row{"type": "set_starred", "starred": true}}
	type outcome struct {
		result row
		err    error
	}
	results := make(chan outcome, 2)
	for range 2 {
		go func() { r, err := f.store.Mutate(t.Context(), tenant(t), m); results <- outcome{r, err} }()
	}
	left, right := <-results, <-results
	if left.err != nil || right.err != nil || left.result["status"] != "ok" || as[row](left.result["conversation"])["revision"] != as[row](right.result["conversation"])["revision"] {
		t.Fatal(left, right)
	}
}

func TestQueueAndPrivacy(t *testing.T) {
	f := open(t)
	key := digest("u")
	path := "batch_pipeline_dev_jobs/"
	for _, id := range []string{"a", "b"} {
		f.put(t, path+id, row{"segment_id": id, "priority": 1, "owner_key": key, "owner_id": "u", "state": "dead", "merge_pending": true, "duration_seconds": 5})
		f.request(t, batch+"redrive-dead", row{"segment_id": id, "stage": "dev"}, 200)
	}
	pull := row{"stage": "dev", "capacity": row{"observed_at": 1700000000, "available_slots": 1}}
	got := as[[]row](f.request(t, batch+"pull", pull, 200)["leases"])
	if len(got) != 1 || as[row](got[0]["item"])["segment_id"] != "a" {
		t.Fatal(got)
	}
	f.put(t, "batch_pipeline_privacy/"+key, row{"blocked": true})
	if len(as[[]row](f.request(t, batch+"pull", pull, 200)["leases"])) != 0 {
		t.Fatal("privacy blocked lease")
	}
}

func TestRequeueRecord(t *testing.T) {
	db := docstoretest.Open(t)
	s := Store{DB: db.Store, Clock: clock.Fixed{T: time.Unix(1700000000, 0)}}
	for _, tc := range []struct {
		reason            string
		blocked, accepted bool
	}{
		{"record_barrier_aged", false, true},
		{"record_admission_refused", false, true},
		{"held_expired", false, false},
		{"record_barrier_aged", true, false},
		{"record_admission_refused", true, false},
	} {
		f := fixture{db: db}
		f.put(t, "batch_pipeline_privacy/"+digest("u"), row{"blocked": tc.blocked})
		const path = "batch_pipeline_dev_jobs/record"
		written := f.put(t, path, row{
			"owner_id": "u", "state": "dead", "dead_letter_reason": tc.reason, "audio_uri": "gs://retained",
			"record_dead_letter_at": 100, "record_dead_letter_deadline_at": 90, "merge_pending": false,
		})
		req := pipelinehttp.Batch{Action: "requeue-record", Stage: "dev", Leases: []pipelinehttp.Lease{{SegmentID: "record"}}}
		out, err := s.Batch(t.Context(), service(t), req)
		if err != nil || (len(out.Accepted) == 1) != tc.accepted || (out.Held["record"] == "privacy_blocked") != tc.blocked {
			t.Fatalf("%+v: %+v %v", tc, out, err)
		}
		doc, err := db.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		if !tc.accepted {
			if !doc.UpdateTime.Equal(written) {
				t.Fatalf("refused requeue mutated %+v", tc)
			}
			continue
		}
		m := doc.Data()
		if m["state"] != "record_pending" || m["available_at"] != seconds(s.Clock.Now()) || m["merge_pending"] != false ||
			m["dead_letter_reason"] != nil || m["record_dead_letter_at"] != nil || m["record_dead_letter_deadline_at"] != nil || m["audio_uri"] != "gs://retained" {
			t.Fatalf("unexpected requeue for %s: %+v", tc.reason, m)
		}
		if again, err := s.Batch(t.Context(), service(t), req); err != nil || len(again.Accepted) != 0 {
			t.Fatalf("repeated requeue: %+v %v", again, err)
		}
	}
}

func TestAgeAndWake(t *testing.T) {
	f := open(t)
	key, wake := strings.Repeat("c", 64), strings.Repeat("a", 32)
	path := "sync_reprocess_outbox/" + key
	req := row{"key": key, "kind": "sync_reprocess", "task_token": wake}
	f.put(t, path, row{"uid": "u", "first_pending_at": 1600000000, "task_token": wake})
	if f.request(t, enrich+"run", req, 200)["reason"] != "age_gate_72h" {
		t.Fatal("age gate")
	}
	f.put(t, path, row{"uid": "u", "due_at": 1700000900, "task_token": wake})
	if f.request(t, enrich+"run", req, 200)["reason"] != "not_due" || f.effects.wakes != 1 || f.effects.calls != 0 {
		t.Fatal(f.effects)
	}
	if f.request(t, enrich+"run", req, 200)["status"] != "stale" {
		t.Fatal("old wake remained valid")
	}
}
func TestFreshQueue(t *testing.T) {
	f := open(t)
	f.store.FreshQueue = "fresh"
	f.store.PrimaryQueue = "base"
	f.store.DemoteAfter = time.Hour
	w := work{Kind: "enrichment", ID: "e", Token: "t", Queue: "fresh", Stage: "dev", Action: enrich + "run"}
	path := "sync_reprocess_outbox/e"
	m := row{"uid": "u", "task_token": "t", "first_pending_at": 1699900000, "dispatch": row{"queue": "fresh", "handler": "h"}}
	f.put(t, path, m)
	got, err := f.store.Claim(t.Context(), service(t), w)
	if err != nil || got.Reason != "fresh_demoted" || got.Rewake == nil || got.Rewake.Queue != "base" {
		t.Fatal(got, err)
	}
	doc, err := f.db.Raw.Doc(path).Get(t.Context())
	if err != nil || as[row](doc.Data()["dispatch"])["handler"] != "h" {
		t.Fatal(err)
	}
	m["first_week_summary"] = row{"window_end_at": 1700000800}
	f.put(t, path, m)
	got, err = f.store.Claim(t.Context(), service(t), w)
	if err != nil || got.Stop != "" {
		t.Fatal(got, err)
	}
}
func TestComputePolicy(t *testing.T) {
	f := open(t)
	path := "batch_pipeline_dev_jobs/x"
	m := row{"owner_id": "u", "token": "w", "state": "leased", "lease_until": 1700000300, "requires_compute_admission": true}
	req := row{"stage": "dev", "leases": []row{{"segment_id": "x", "token": "w"}}}
	run := func() row { f.put(t, path, m); return f.request(t, batch+"authorize-compute", req, 200) }
	if as[map[string]int](run()["retry_after"])["x"] != 86400 {
		t.Fatal("missing intake was priced")
	}
	m["duration_seconds"] = 10
	if len(as[[]string](run()["allowed"])) != 0 {
		t.Fatal("missing policy authorized")
	}
	m["policy"] = row{"provider_reason": "byok"}
	if len(as[[]string](run()["allowed"])) != 1 {
		t.Fatal("lost admitted funding")
	}
}

func TestParkedRetention(t *testing.T) {
	const now = 59*86400 + 100
	m := row{"state": "quarantine_parked", "recovery_state": "parked", "merge_pending": false, "quarantine_reason": "worker_failed", "audio_uri": "gs://based-hardware-batch-pipeline-staging/batch-pipeline/ns/session-staging/a"}
	check := func(want bool) {
		t.Helper()
		patch, ok := redrive(m, "requeue-quarantined", now)
		if ok != want || ok && (patch["service_recovery"] != true || patch["quarantine_parked_at"] != docstore.DeleteField || patch["recovery_state"] != docstore.DeleteField) {
			t.Fatal(m, patch, ok)
		}
	}
	check(false)
	m["enqueued_at"] = int64(101)
	check(true)
	m["audio_staged_at"] = 100.0
	check(false)
	m["audio_staged_at"] = 100.1
	check(true)
	// Kept inputs have no age limit, but still need a usable clock.
	m["audio_uri"], m["audio_staged_at"] = "gs://based-hardware-batch-pipeline-staging/batch-pipeline/ns/owners/a", 1.0
	check(true)
	delete(m, "audio_staged_at")
	delete(m, "enqueued_at")
	check(false)
	m["enqueued_at"] = int64(101)
	delete(m, "audio_uri")
	check(false)
}

type exhaustedPolicy struct{}

func (exhaustedPolicy) Reserve(context.Context, apix.Call, Reservation) (Decision, error) {
	return Decision{Reason: "allowance_exhausted"}, nil
}

func TestExhaustionBeforeDefer(t *testing.T) {
	f := open(t)
	f.store.Compute = exhaustedPolicy{}
	path := "batch_pipeline_dev_jobs/x"
	f.put(t, path, row{"owner_id": "u", "token": "w", "state": "leased", "lease_until": 1700000300, "requires_compute_admission": true, "duration_seconds": 40})
	d, err := f.store.admitOne(t.Context(), service(t), "dev", pipelinehttp.Lease{SegmentID: "x", Token: "w"})
	if err != nil || d.Allowed || d.Reason != "allowance_exhausted" {
		t.Fatal(d, err)
	}
	got, err := f.db.Raw.Doc(path).Get(t.Context())
	if err != nil || got.Data()["allowance_waited"] != true || got.Data()["compute_admission_token"] != nil {
		t.Fatal("denial was not durable", err)
	}
}
