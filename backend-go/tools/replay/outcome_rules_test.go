package main

import (
	"encoding/json"
	"testing"
)

func TestServingOutcomeGate(t *testing.T) {
	python := &observation{OrdinarySyncDiagnostic: true, Status: "completed", ProviderCalls: []string{"notes"}}
	goRun := &observation{
		OrdinarySyncDiagnostic: true, Status: "completed",
		ProviderCalls: []string{"notes", "notes"},
		Webhooks: []any{
			map[string]any{"app": "integration", "idempotency_key": "one"},
			map[string]any{"app": "integration", "idempotency_key": "two"},
		},
		BeforeErasure: &beforeErasure{},
		GoEvidence: map[string]any{
			"post_erasure": map[string]any{"writes": json.Number("1"), "provider_calls": json.Number("0")},
		},
	}
	entry := caseReport{Differences: []difference{
		{Path: "/before_erasure/derived_documents/users~1owner~1pipeline_ledger~1one/revision", Kind: "different_value"},
		{Path: "/conversation/finalization_job_id", Kind: "missing_in_python"},
		{Path: "/before_erasure/conversation/home_display", Kind: "different_value"},
		{Path: "/conversation/structured/overview", Kind: "different_value"},
		{Path: "/conversation/status", Kind: "different_value"},
		{Path: "/go/conversation/finalization_job_id", Kind: "invalid_binding"},
	}}
	applyOutcomeGate(&entry, python, goRun)
	blocking := make(map[string]bool)
	for _, diff := range entry.Differences {
		blocking[diff.Path] = diff.Reason == ""
	}
	for _, path := range []string{
		"/before_erasure/conversation/home_display", "/conversation/structured/overview", "/conversation/status",
		"/go/conversation/finalization_job_id", "/provider_outcome", "/go/webhooks/integration", "/go/post_erasure/writes",
	} {
		if !blocking[path] {
			t.Errorf("outcome gate did not block %s", path)
		}
	}
	for _, diff := range entry.Differences[:2] {
		if diff.Reason != outcomeMetadataReason {
			t.Errorf("metadata difference still blocks: %s", diff.Path)
		}
	}
}

func TestServingProviderOutcome(t *testing.T) {
	for _, test := range []struct {
		name, status    string
		python, goCalls []string
		refused, fails  bool
	}{
		{name: "happy path exact", status: "completed", python: []string{"notes"}, fails: true},
		{name: "fewer calls on failure", status: "failure", python: []string{"notes"}},
		{name: "no calls on refusal", status: "completed", refused: true},
		{name: "refused even when both lanes billed", status: "completed", refused: true, fails: true,
			python: []string{"notes"}, goCalls: []string{"notes"}},
	} {
		t.Run(test.name, func(t *testing.T) {
			python := &observation{Status: test.status, ProviderCalls: test.python}
			goRun := &observation{Status: test.status, ProviderCalls: test.goCalls,
				GoEvidence: map[string]any{"serving_refused": test.refused}}
			var diffs []difference
			addProviderOutcomeDifferences(&diffs, python, goRun)
			if (len(diffs) != 0) != test.fails {
				t.Fatalf("provider differences = %v", diffs)
			}
		})
	}
}
