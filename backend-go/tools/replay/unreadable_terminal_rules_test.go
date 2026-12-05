package main

import "testing"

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
