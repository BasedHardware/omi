package main

import (
	"encoding/json"
	"strconv"
	"testing"
	"time"
)

func TestHomeLedgerClockRule(t *testing.T) {
	const doc = "users/u/pipeline_ledger/capture"
	base := "/derived_documents/" + escapePointer(doc) + "/"
	epoch := func(stamp time.Time) json.Number {
		return json.Number(strconv.FormatInt(stamp.Unix(), 10))
	}
	newRun := func(delay time.Duration) *observation {
		run := ruleRun()
		ready := run.Started.Add(delay)
		done := ready.Add(time.Second)
		run.PreservedFields = map[string][]string{doc: {"end_at"}}
		run.Derived[doc] = map[string]any{
			"end_at": epoch(run.Started.Add(-time.Second)), "home_ready_at": epoch(ready),
			"episode_done_at": epoch(done), "updated_at": epoch(done),
			"expires_at": wrappedStamp(done.Add(26 * time.Hour)), "stage": "done", "terminal": true,
		}
		return run
	}
	for _, tc := range []struct {
		name   string
		mutate func(*observation)
	}{
		{"valid", nil},
		{"missing preserved anchor", func(run *observation) { run.PreservedFields = nil }},
		{"anchor after Home", func(run *observation) {
			mustMap(run.Derived[doc])["end_at"] = epoch(run.Started.Add(time.Minute))
		}},
		{"clock preserved instead of written", func(run *observation) {
			run.PreservedFields[doc] = append(run.PreservedFields[doc], "home_ready_at", "episode_done_at")
		}},
		{"reversed ordering", func(run *observation) {
			mustMap(run.Derived[doc])["episode_done_at"] = epoch(run.Started)
		}},
		{"wrong TTL", func(run *observation) {
			mustMap(run.Derived[doc])["expires_at"] = wrappedStamp(run.Started.Add(24 * time.Hour))
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			py, goRun := newRun(time.Second), newRun(2*time.Second)
			if tc.mutate != nil {
				tc.mutate(goRun)
			}
			findings := compareObservations(py, goRun)
			for _, field := range []string{"home_ready_at", "episode_done_at"} {
				if got, want := hasUnexplainedAt(findings, base+field), tc.mutate != nil; got != want {
					t.Fatalf("%s unexplained = %t, want %t: %+v", field, got, want, findings)
				}
				if !hasKindPath(findings, "different_value", base+field) {
					t.Fatalf("missing %s finding: %+v", field, findings)
				}
			}
			if !hasUnexplainedAt(findings, base+"updated_at") {
				t.Fatalf("Home rule cleared an unrelated clock: %+v", findings)
			}
		})
	}
	t.Run("pre-erasure uses its own preservation evidence", func(t *testing.T) {
		py, goRun, _ := pairedErasureRuns(t)
		for i, run := range []*observation{py, goRun} {
			clockRun := newRun(time.Duration(i+1) * time.Second)
			run.Started = clockRun.Started
			run.Finished = clockRun.Finished
			run.BeforeErasure.Finished = clockRun.Finished.Add(-time.Second)
			run.BeforeErasure.Derived[doc] = clockRun.Derived[doc]
			run.BeforeErasure.PreservedFields = clockRun.PreservedFields
		}
		path := "/before_erasure" + base + "home_ready_at"
		findings := compareObservations(py, goRun)
		if !hasKindPath(findings, "different_value", path) || hasUnexplainedAt(findings, path) {
			t.Fatalf("pre-erasure Home clock was not reviewed: %+v", findings)
		}
		goRun.BeforeErasure.PreservedFields = nil
		if findings := compareObservations(py, goRun); !hasUnexplainedAt(findings, path) {
			t.Fatalf("pre-erasure Home clock cleared without its anchor: %+v", findings)
		}
	})

}
