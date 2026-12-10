package main

import (
	"encoding/json"
	"os"
	"testing"
)

func TestUnreadableFoldedStatusRequiresExactTerminalCustody(t *testing.T) {
	tests := []struct {
		name        string
		field       string
		value       any
		wantInvalid bool
	}{
		{name: "valid"},
		{name: "active custody", field: "status", value: "queued", wantInvalid: true},
		{name: "different cause", field: "last_failure_code", value: "provider_failed", wantInvalid: true},
		{name: "stale custody", field: "finalization_owner_epoch", value: int64(1), wantInvalid: true},
		{name: "foreign conversation", field: "conversation_id", value: "other", wantInvalid: true},
		{name: "wrong job", field: "job_id", value: "other", wantInvalid: true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			run := ruleRun()
			run.OwnerID, run.ConversationID = "owner", "capture"
			run.Status = "failure"
			run.GoEvidence = map[string]any{"job": map[string]any{
				"state": "dead_letter", "outcome": "failure", "cause": "conversation_unreadable",
			}}
			const id = "admitted-job"
			run.Admitted = &admission{Job: id, Engine: "go", Revision: 1, OwnerEpoch: 2}
			custody := map[string]any{
				"generation": "conversation_v1", "job_id": id, "uid": run.OwnerID, "conversation_id": run.ConversationID,
				"processing_trigger": "sync_update", "finalization_engine": "go",
				"finalization_revision": int64(1), "finalization_owner_epoch": int64(2),
				"status": "dead_letter", "terminal_outcome": "failure", "last_failure_code": "conversation_unreadable",
			}
			run.Document = map[string]any{
				"status": "completed", "finalization_status": "dead_letter", "finalization_engine": "go",
				"finalization_revision": int64(1), "finalization_owner_epoch": int64(2), "go_finalization_custody": custody,
			}
			if tt.field != "" {
				custody[tt.field] = tt.value
			}
			var diffs []difference
			validateAdmissionBinding(&diffs, "/go", run, true)
			path := "/go/conversation/finalization_job_id"
			if got := hasKindPath(diffs, "invalid_binding", path); got != tt.wantInvalid {
				t.Fatalf("invalid binding for %s: got %t, want %t (%+v)", path, got, tt.wantInvalid, diffs)
			}
			if got := hasKindPath(diffs, "invalid_binding", "/go/conversation/finalization_engine"); got != tt.wantInvalid {
				t.Fatalf("invalid owner fence: got %t, want %t (%+v)", got, tt.wantInvalid, diffs)
			}
		})
	}
}

func TestUnreadableTerminalConsequencesSurviveValueFreeReport(t *testing.T) {
	python, goRun := ruleRun(), ruleRun()
	python.Status, goRun.Status = "parked", "failure"
	python.Document = map[string]any{"transcript_segments": "fixture-ciphertext"}
	goRun.Document = map[string]any{
		"transcript_segments": "fixture-ciphertext",
		"finalization_status": "dead_letter",
	}
	goRun.GoEvidence = map[string]any{
		"job": map[string]any{"state": "dead_letter", "cause": "conversation_unreadable"},
	}
	caseData := replayCase{Name: unreadableReplayCase, Python: python, Go: goRun}
	entry := caseReport{
		replayCase: caseData,
		Differences: []difference{
			{Path: "/go/admitted", Kind: "invalid_binding"},
			{Path: "/go/admitted/other", Kind: "invalid_binding"},
			{Path: "/status", Kind: "different_value"},
		},
	}
	markUnreadableTerminalConsequences(&entry, python, goRun)
	out := report{Cases: []caseReport{entry}}
	stripReportValues(&out)
	got := out.Cases[0]
	if got.Python != nil || got.Go != nil || !got.Differences[0].UnreadableTerminalConsequence ||
		got.Differences[1].UnreadableTerminalConsequence || !got.Differences[2].UnreadableTerminalConsequence {
		t.Fatalf("value-free report lost exact terminal evidence: %+v", got)
	}

	entry.Differences[0].UnreadableTerminalConsequence = false
	python.ProviderCalls = []string{"notes"}
	markUnreadableTerminalConsequences(&entry, python, goRun)
	if entry.Differences[0].UnreadableTerminalConsequence {
		t.Fatal("a provider call invalidates the terminal exception")
	}
	python.ProviderCalls = nil
	python.Document = map[string]any{"transcript_segments": "different-ciphertext"}
	markUnreadableTerminalConsequences(&entry, python, goRun)
	if entry.Differences[0].UnreadableTerminalConsequence {
		t.Fatal("different ciphertext invalidates the terminal exception")
	}
}

func TestUnreadableParkedStockDifferences(t *testing.T) {
	raw, err := os.ReadFile("../../../backend/tests/fixtures/dormant_outbox_rollback.json")
	if err != nil {
		t.Fatal(err)
	}
	var capture struct {
		Cases json.RawMessage `json:"cases"`
	}
	if err := json.Unmarshal(raw, &capture); err != nil {
		t.Fatal(err)
	}
	tests := []struct {
		name       string
		mutate     func(*observation, *observation, map[string]any, map[string]any)
		wantStatus bool
		wantMarker bool
	}{
		{name: "captured terminal rows", wantStatus: true, wantMarker: true},
		{name: "Go marker is non-null", mutate: func(_, _ *observation, _, goRow map[string]any) {
			goRow["summary_seen_by"] = "active-claim"
		}, wantStatus: true},
		{name: "Go outbox lease is live", mutate: func(_, _ *observation, _, goRow map[string]any) {
			goRow["lease_until"] = int64(10)
		}},
		{name: "Python row belongs to a different conversation", mutate: func(_, _ *observation, pyRow, _ map[string]any) {
			pyRow["conversation_id"] = "other"
		}},
		{name: "Go recorded fanout", mutate: func(_, goRun *observation, _, _ map[string]any) {
			goRun.QueueFanout = "fanout"
		}},
		{name: "Go called a provider", mutate: func(_, goRun *observation, _, _ map[string]any) {
			goRun.ProviderCalls = []string{"notes"}
		}},
		{name: "Go conversation is still processing", mutate: func(_, goRun *observation, _, _ map[string]any) {
			if document, ok := goRun.Document.(map[string]any); ok {
				document["status"] = "processing"
			}
		}, wantMarker: true},
		{name: "Go created an attention item", mutate: func(_, goRun *observation, _, _ map[string]any) {
			path := "users/" + goRun.OwnerID + "/processing_attention_items/conv-summary:" + goRun.ConversationID + ":1"
			goRun.Derived[path] = map[string]any{"failure_code": "conversation_unreadable"}
		}, wantMarker: true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			cases, err := decodeCases(capture.Cases)
			if err != nil || len(cases) != 1 {
				t.Fatalf("expected one rollback witness, got %d: %v", len(cases), err)
			}
			c := cases[0]
			c.Python.Status, c.Go.Status = "parked", "failure"
			c.Go.GoEvidence = map[string]any{"job": map[string]any{"state": "dead_letter", "cause": "conversation_unreadable"}}
			for key, value := range c.Python.Derived {
				pyRow, pyOK := value.(map[string]any)
				goRow, goOK := c.Go.Derived[key].(map[string]any)
				pyOwner, pyOwnerOK := pyRow["uid"].(string)
				goOwner, goOwnerOK := goRow["uid"].(string)
				if !pyOK || !goOK || !pyOwnerOK || !goOwnerOK {
					t.Fatal("missing bound rollback rows")
				}
				c.Python.OwnerID, c.Go.OwnerID = pyOwner, goOwner
				if tt.mutate != nil {
					tt.mutate(c.Python, c.Go, pyRow, goRow)
				}
				diffs := compareObservations(c.Python, c.Go)
				entry := caseReport{replayCase: c, Differences: diffs}
				markUnreadableTerminalConsequences(&entry, c.Python, c.Go)
				want := map[string]bool{
					"/conversation/finalization_status":                             tt.wantStatus,
					"/derived_documents/" + escapePointer(key) + "/summary_seen_by": tt.wantMarker,
				}
				for _, diff := range diffs {
					if expected, ok := want[diff.Path]; ok && diff.Kind == "missing_in_python" {
						if (diff.Reason != "") != expected {
							t.Errorf("unexpected stock disposition: %+v", diff)
						}
						delete(want, diff.Path)
					}
				}
				if len(want) != 0 {
					t.Fatalf("missing captured stock differences: %v", want)
				}
			}
		})
	}
}
