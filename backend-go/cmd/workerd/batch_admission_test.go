package main

import (
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestBatchAdmission(t *testing.T) {
	t.Parallel()
	// The stable bucket for this synthetic owner is 428 basis points.
	for _, bp := range []int{-1, 0, 428, 429, 500, 501, 10000} {
		b := batchEnrichment{basisPoints: bp, resolve: batchFixtureProfile}
		if b.admit("fixture-owner17") != (bp == 429 || bp == 500) || b.admit("") || b.admit("fixture-owner") {
			t.Fatalf("rollout %d", bp)
		}
		b.resolve = nil
		if b.admit("fixture-owner17") {
			t.Fatal("missing profile admitted")
		}
	}
	var cfg sessionConfig
	if err := cfg.read(func(string) (string, bool) { return "", false }); err != nil || cfg.profile != nil || cfg.summaryBasisPoints != 0 {
		t.Fatalf("default must stay on Python: %v", err)
	}
}

func TestBatchCandidates(t *testing.T) {
	t.Parallel()
	registry := prometheus.NewRegistry()
	observe := registerBatchCandidates(registry)
	s := session.Session{ID: "fixture-session", Revision: 1}
	now := time.Unix(200000, 0).UTC()
	source := batchSource(now, "batch_sync_v1")
	row := map[string]any{"version": int64(1), "task_token": "sensitive", "go_session_summary": s.ID, "dormant": false, "summary_lane": "batch", "summary_repair": false, "effects_only": false, "uid": source["uid"], "conversation_id": source["id"], "due_at": now.Unix(), "first_pending_at": now.Unix()}
	observe(s, source, row, now, false)
	observe(s, source, row, now, true)
	source["smart_merge"] = map[string]any{"survivor_id": "sensitive"}
	observe(s, source, row, now, true)
	row["due_at"] = now.Add(time.Minute).Unix()
	observe(s, source, row, now, true)
	got, err := registry.Gather()
	if err != nil || len(got) != 1 || got[0].GetName() != "omi_go_batch_summary_sources_total" {
		t.Fatal(err)
	}
	want := map[string]bool{"source_candidate": true, "merge": true, "not_due": true, "other_route": true}
	for _, m := range got[0].GetMetric() {
		if len(m.Label) != 1 || !want[m.Label[0].GetValue()] || m.GetCounter().GetValue() != 1 {
			t.Fatalf("unexpected observation: %v", m)
		}
		delete(want, m.Label[0].GetValue())
	}
	if len(want) != 0 {
		t.Fatalf("missing: %v", want)
	}
}

func TestBatchAdmissionReadback(t *testing.T) {
	t.Parallel()
	for _, bp := range []int{0, 500, 501} {
		reg := prometheus.NewRegistry()
		b := &batchEnrichment{resolve: batchFixtureProfile, basisPoints: bp}
		registerBatchAdmission(reg, &sessionRuntime{nativeSummary: b})
		b.observeClaim(false, nil)
		b.observeClaim(true, nil)
		b.observeClaim(false, &finalization.BatchNotDueError{})
		b.observeClaim(false, &finalizationdocs.SessionHandbackError{})
		b.observeClaim(false, finalization.ErrStale)
		b.observeClaim(false, finalization.ErrSourceChanged)
		b.observeClaim(false, finalization.ErrInvalid)
		got, err := reg.Gather()
		if err != nil || len(got) != 2 || len(got[1].Metric) != 7 || (got[0].Metric[0].GetGauge().GetValue() == 500) != (bp == 500) {
			t.Fatalf("cohort %d, metrics %v, error %v", bp, got, err)
		}
	}
	reg := prometheus.NewRegistry()
	registerBatchAdmission(reg, nil)
	got, err := reg.Gather()
	if err != nil || len(got) != 1 || got[0].Metric[0].GetGauge().GetValue() != 0 {
		t.Fatal("unbound runtime reported a cohort")
	}
}
