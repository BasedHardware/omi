package main

import (
	"slices"
	"strings"
)

const outcomeMetadataReason = "SCA-6041: internal metadata outside the outcome-equivalence gate"

func applyOutcomeGate(entry *caseReport, python, goRun *observation) {
	addProviderOutcomeDifferences(&entry.Differences, python, goRun)
	validateOutcomeCustody(&entry.Differences, goRun)
	validateOutcomeFanout(&entry.Differences, "python", python)
	validateOutcomeFanout(&entry.Differences, "go", goRun)
	validateErasureActivity(&entry.Differences, goRun)

	for i := range entry.Differences {
		diff := &entry.Differences[i]
		if diff.Reason != "" {
			continue
		}
		switch {
		case diff.UnreadableTerminalConsequence && unreadableFoldedStatusBinds(goRun):
			if diff.Path == "/status" && conversationOutcome(python) == conversationOutcome(goRun) {
				diff.Reason = "both unreadable conversations retain the same status and ciphertext; Go's failed job binds to its admission"
			}
			if diff.Path == "/go/admitted" && goRun.Admitted.Fanout == "" && goRun.QueueFanout == "" {
				diff.Reason = "the bound unreadable job failed before acquiring any fanout"
			}
		case strings.HasPrefix(diff.Path, "/provider_calls/"):
			diff.Reason = "provider mix is diagnostic; the gate compares total provider calls"
		case !outcomePath(*diff):
			diff.Reason = outcomeMetadataReason
		}
	}
}

func outcomePath(diff difference) bool {
	path := strings.TrimPrefix(diff.Path, "/before_erasure")
	parts := pointerParts(path)
	if len(parts) == 0 {
		return true
	}
	switch parts[0] {
	case "status", "admitted", "provider_outcome":
		return true
	case "conversation":
		if len(parts) >= 3 && parts[1] == "structured" && parts[2] == "title_provenance" {
			return false
		}
		return len(parts) == 1 || slices.Contains([]string{
			"status", "discarded", "deleted", "is_deleted", "transcript_segments",
			"transcript_segments_compressed", "structured", "summary", "home_display",
			"user_corrections", "user_corrections_compressed",
		}, parts[1])
	case "effects":
		return len(parts) == 1 || parts[1] == "erasure"
	case "webhooks":
		// Presence and delivery counts are outcomes. The recorded payload
		// also carries generated metadata from the sending implementation.
		return len(parts) <= 3
	case "python", "go":
		if len(parts) < 2 {
			return true
		}
		switch parts[1] {
		case "admitted", "before_erasure", "custody", "post_erasure", "webhooks":
			return true
		case "conversation":
			return len(parts) >= 3 && slices.Contains([]string{
				"finalization_engine", "finalization_owner_epoch", "finalization_revision", "finalization_job_id", "fanout_key",
			}, parts[2])
		}
	}
	return false
}

func conversationOutcome(run *observation) string {
	if documentField(run, "discarded") == true {
		return "discarded"
	}
	status, ok := documentField(run, "status").(string)
	if !ok {
		return ""
	}
	return status
}

func addProviderOutcomeDifferences(diffs *[]difference, python, goRun *observation) {
	reference, candidate := len(python.ProviderCalls), len(goRun.ProviderCalls)
	if refusedProviderWork(goRun) || refusedProviderWork(python) {
		if reference != 0 || candidate != 0 {
			addDifference(diffs, "/provider_outcome", "provider_calls_on_refusal")
		}
		return
	}
	if candidate > reference || python.Status == "completed" && goRun.Status == "completed" && candidate != reference {
		addDifference(diffs, "/provider_outcome", "provider_call_count_mismatch")
	}
}

func refusedProviderWork(run *observation) bool {
	return run.GoEvidence["serving_refused"] == true || run.Status == "fenced" || run.Status == "refused" || run.Status == "erased" ||
		(run.Status == "bypassed" && run.Admitted == nil)
}

func validateOutcomeCustody(diffs *[]difference, run *observation) {
	if run.Admitted == nil || run.Admitted.Engine != "go" ||
		(run.Status != "completed" && run.Status != "discarded") {
		return
	}
	view := *run
	if run.BeforeErasure != nil {
		view.Document = run.BeforeErasure.Document
	}
	custody := documentField(&view, "go_finalization_custody")
	if !completedFoldedStatusBinds(&view) || objectField(custody, "terminal_outcome") != "success" ||
		objectField(custody, "fanout_status") != "completed" {
		addDifference(diffs, "/go/custody", "invalid_binding")
	}
}

func validateOutcomeFanout(diffs *[]difference, side string, run *observation) {
	seen := make(map[string]bool)
	for _, webhook := range run.Webhooks {
		app, ok := objectField(webhook, "app").(string)
		if !ok || app == "" {
			addDifference(diffs, "/"+side+"/webhooks", "invalid_destination")
			continue
		}
		if seen[app] {
			addDifference(diffs, "/"+side+"/webhooks/"+escapePointer(app), "duplicate_fanout")
		}
		seen[app] = true
	}
}

func validateErasureActivity(diffs *[]difference, run *observation) {
	if run.BeforeErasure == nil && run.Status != "erased" {
		return
	}
	evidence := run.GoEvidence["post_erasure"]
	for _, counter := range []string{"writes", "provider_calls"} {
		count, ok := integerValue(objectField(evidence, counter))
		if !ok || count != 0 {
			addDifference(diffs, "/go/post_erasure/"+counter, "invalid_erasure_activity")
		}
	}
}
