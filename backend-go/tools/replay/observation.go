package main

import (
	"encoding/json"
	"fmt"
	"maps"
	"strconv"
	"strings"
)

func compareObservations(python, goRun *observation) []difference {
	return compareObservationsForRun(
		python,
		goRun,
		generatedHomeTokenCounts([]replayCase{{Python: python}}, false),
		generatedHomeTokenCounts([]replayCase{{Go: goRun}}, true),
	)
}

func compareObservationsForRun(python, goRun *observation, pythonTokens, goTokens map[string]int) []difference {
	diffs := []difference{}
	compareValue(&diffs, "/status", python.Status, goRun.Status)
	compareAdmissions(&diffs, python, goRun)
	compareDocuments(&diffs, python, goRun)
	compareObject(&diffs, "/effects", python.Effects, goRun.Effects)
	compareObject(&diffs, "/provider_calls", countProviderCalls(python.ProviderCalls), countProviderCalls(goRun.ProviderCalls))
	compareObject(&diffs, "/webhooks", webhookGroups(python), webhookGroups(goRun))
	pythonFinalization, goFinalization := finalizationBeforeErasure(&diffs, python, goRun)
	pairedErasure := pythonFinalization != python && goFinalization != goRun
	if !pairedErasure {
		if python.BeforeErasure == nil && goRun.BeforeErasure == nil && python.Effects["erasure"] == nil && goRun.Effects["erasure"] == nil {
			reviewAssignmentIndexPresence(diffs, python, goRun)
		}
		reviewSpeakerDifferences(&diffs, pythonFinalization, goFinalization)
		reviewClearedSummarySeenBy(diffs, python, goRun, nil, nil)
	}
	reviewRuledSyncWrites(&diffs, python, goRun)
	applyComparisonRules(diffs, python, goRun, pythonTokens, goTokens)
	if pairedErasure {
		reviewPostErasurePrivacy(diffs, python, goRun, pythonFinalization, goFinalization)
		if !batchPrivacyWithinBudget(python, goRun) {
			addDifference(&diffs, "/go/firestore_operations/batch_pipeline_privacy_document_after_erasure", "invalid_operations")
		}
		preWipe := []difference{}
		compareDocuments(&preWipe, pythonFinalization, goFinalization)
		reviewAssignmentIndexPresence(preWipe, pythonFinalization, goFinalization)
		reviewSpeakerDifferences(&preWipe, pythonFinalization, goFinalization)
		reviewRuledSyncWrites(&preWipe, pythonFinalization, goFinalization)
		pyPreTokens := homeTokenCountsForView(pythonTokens, python, pythonFinalization)
		goPreTokens := homeTokenCountsForView(goTokens, goRun, goFinalization)
		applyComparisonRules(preWipe, pythonFinalization, goFinalization, pyPreTokens, goPreTokens)
		if python.Derived != nil && goRun.Derived != nil {
			reviewClearedSummarySeenBy(preWipe, pythonFinalization, goFinalization, python.Derived, goRun.Derived)
		}
		validateActiveTimestampEvidence(&preWipe, "python", pythonFinalization)
		validateActiveTimestampEvidence(&preWipe, "go", goFinalization)
		validateHomeTokenEvidence(&preWipe, "python", pythonFinalization, pyPreTokens)
		validateHomeTokenEvidence(&preWipe, "go", goFinalization, goPreTokens)
		validateBinding(&preWipe, "/python", pythonFinalization, false)
		validateBinding(&preWipe, "/go", goFinalization, true)
		validateReviewedGoOnlyFields(&preWipe, pythonFinalization, goFinalization)
		for _, diff := range preWipe {
			diff.Path = "/before_erasure" + diff.Path
			diffs = append(diffs, diff)
		}
	}
	validateActiveTimestampEvidence(&diffs, "python", python)
	validateActiveTimestampEvidence(&diffs, "go", goRun)
	validateBatchPrivacyEvidence(&diffs, "python", pythonFinalization)
	validateBatchPrivacyEvidence(&diffs, "go", goFinalization)
	validateBatchPrivacyPair(&diffs, pythonFinalization, goFinalization)
	validateHomeTokenEvidence(&diffs, "python", python, pythonTokens)
	validateHomeTokenEvidence(&diffs, "go", goRun, goTokens)
	validateBinding(&diffs, "/python", python, false)
	validateBinding(&diffs, "/go", goRun, true)
	validateReviewedGoOnlyFields(&diffs, python, goRun)
	return diffs
}

func compareDocuments(diffs *[]difference, python, goRun *observation) {
	pyView, goView := withoutRetiredEpisodes(python), withoutRetiredEpisodes(goRun)
	pyDoc, goDoc := pyView.Document, goConversation(&goView)
	pyEpisode, goEpisode := objectField(pyDoc, "episode_id"), objectField(goDoc, "episode_id")
	if pyFields, ok := pyDoc.(map[string]any); ok && pyEpisode != nil && goEpisode == nil {
		if goFields, ok := goDoc.(map[string]any); ok {
			pyFields, goFields = maps.Clone(pyFields), maps.Clone(goFields)
			delete(pyFields, "episode_id")
			delete(goFields, "episode_id")
			pyDoc, goDoc = pyFields, goFields
		}
	}
	compareValue(diffs, "/conversation", pyDoc, goDoc)
	if goEpisode != nil && equalReplayValue(pyEpisode, goEpisode) {
		addDifference(diffs, "/conversation/episode_id", "unexpected_retired_field")
	}
	compareDerivedDocuments(diffs, &pyView, &goView)
}

func applyComparisonRules(diffs []difference, python, goRun *observation, pythonTokens, goTokens map[string]int) {
	for i := range diffs {
		diff := &diffs[i]
		if diff.Reason == "" {
			diff.Reason = approvedSettledOutboxDifference(diff.Path, python, goRun)
		}
		switch diff.Kind {
		case "different_value":
			if diff.Reason == "" && diff.Path == "/conversation/structured/emoji" && emptyDiscardEmojis(python, goRun) {
				diff.Reason = emptyDiscardEmojiReason
			}
			if diff.Reason == "" {
				diff.Reason = approvedTimestampDifference(diff.Path, python, goRun)
			}
			if diff.Reason == "" {
				var failureReason string
				diff.Reason, failureReason = protectedDifferenceEvidence(diff.Path, python, goRun)
				if diff.Reason == "" && diff.FailureReason == "" {
					diff.FailureReason = failureReason
				}
			}
			if diff.Reason == "" {
				diff.Reason = allowedHomeTokenDifference(diff.Path, python, goRun, pythonTokens, goTokens)
			}
			if diff.Reason == "" {
				diff.Reason = approvedGoOnlyDifference(diff.Path, python, goRun)
			}
			if diff.Reason == "" {
				diff.Reason = approvedBatchPrivacyDifference(diff.Path, python, goRun)
			}
			if diff.Reason == "" && webhookMatches(diff.Path, python) && webhookMatches(diff.Path, goRun) {
				diff.Reason = "both webhook keys bind to their own admitted fanout"
			}
		case "missing_in_go":
			if diff.Reason == "" {
				var failureReason string
				diff.Reason, failureReason = protectedDifferenceEvidence(diff.Path, python, goRun)
				if diff.Reason == "" && diff.FailureReason == "" {
					diff.FailureReason = failureReason
				}
			}
			if diff.Reason == "" && unported(diff.Path) {
				diff.Kind = "unported"
			}
		case "missing_in_python":
			if diff.Reason == "" {
				var failureReason string
				diff.Reason, failureReason = protectedDifferenceEvidence(diff.Path, python, goRun)
				if diff.Reason == "" && diff.FailureReason == "" {
					diff.FailureReason = failureReason
				}
			}
			if diff.Reason == "" {
				diff.Reason = approvedGoOnlyDifference(diff.Path, python, goRun)
			}
		}
	}
}

func ordinarySyncDiagnosticPair(python, goRun *observation) bool {
	return python.OrdinarySyncDiagnostic && goRun.OrdinarySyncDiagnostic
}

func compareAdmissions(diffs *[]difference, python, goRun *observation) {
	switch {
	case python.Admitted != nil && goRun.Admitted != nil:
		compareValue(diffs, "/admitted/own_key", python.Admitted.OwnKey, goRun.Admitted.OwnKey)
	case python.Admitted != nil:
		addDifference(diffs, "/admitted", "missing_in_go")
	case goRun.Admitted != nil:
		diff := difference{Path: "/admitted", Kind: "missing_in_python"}
		if ordinarySyncDiagnosticPair(python, goRun) && goRun.Admitted.Engine == "go" {
			diff.Reason = "ordinary_sync_python_callback_without_admission"
		}
		*diffs = append(*diffs, diff)
	}
}

// A bound Go fanout key is validated against its own queue and job.
func goConversation(goRun *observation) any {
	doc, ok := goRun.Document.(map[string]any)
	if !ok || !goAdmissionBinds(goRun) {
		return goRun.Document
	}
	fields := maps.Clone(doc)
	delete(fields, "fanout_key")
	return fields
}

func countProviderCalls(calls []string) map[string]any {
	counts := make(map[string]int)
	for _, lane := range calls {
		counts[lane]++
	}
	fields := make(map[string]any, len(counts))
	for lane, count := range counts {
		fields[lane] = json.Number(strconv.Itoa(count))
	}
	return fields
}

func documentField(run *observation, field string) any {
	return objectField(run.Document, field)
}

func objectField(value any, field string) any {
	doc, ok := value.(map[string]any)
	if !ok {
		return nil
	}
	return doc[field]
}

func timestampInWindow(run *observation) bool {
	return run.UpdatedAtChanged && validTimestampValue(run, documentField(run, "updated_at"))
}

func validateBinding(diffs *[]difference, side string, run *observation, goSide bool) {
	if run == nil {
		return
	}
	if !goSide || !provedJobdDeparture(run) {
		validateAdmissionBinding(diffs, side, run, goSide)
	}
	if run.Admitted == nil {
		return
	}
	ids := run.Admitted
	for i, value := range run.Webhooks {
		if objectField(value, "app") != "developer-created" && objectField(value, "idempotency_key") != ids.Fanout {
			addDifference(diffs, fmt.Sprintf("%s/webhooks/%d/idempotency_key", side, i), "invalid_binding")
		}
	}
}

func validateAdmissionBinding(diffs *[]difference, side string, run *observation, goSide bool) {
	if goSide {
		validateGoFenceBinding(diffs, side, run)
		validateGoMinimumBinding(diffs, side, run)
	}
	if run.Admitted == nil {
		if run.QueueFanout != "" {
			addDifference(diffs, side+"/admitted", "invalid_binding")
		}
		return
	}
	ids := run.Admitted
	if ids.Job == "" || ids.Fanout == "" || run.QueueFanout != ids.Fanout {
		addDifference(diffs, side+"/admitted", "invalid_binding")
	}
	if run.Document != nil && documentField(run, "finalization_job_id") != ids.Job && (!goSide || !unreadableFoldedStatusBinds(run)) {
		addDifference(diffs, side+"/conversation/finalization_job_id", "invalid_binding")
	}
	if actual := documentField(run, "fanout_key"); (actual != nil || goSide && len(run.Webhooks) > 0) && actual != ids.Fanout {
		addDifference(diffs, side+"/conversation/fanout_key", "invalid_binding")
	}
}

func webhookGroups(run *observation) map[string]any {
	groups := make(map[string][]any)
	for _, webhook := range run.Webhooks {
		app, ok := objectField(webhook, "app").(string)
		if !ok || app == "" {
			app = "unknown"
		}
		groups[app] = append(groups[app], webhook)
	}
	out := make(map[string]any, len(groups))
	for app, deliveries := range groups {
		out[app] = deliveries
	}
	return out
}

func webhookMatches(path string, run *observation) bool {
	suffix, ok := strings.CutPrefix(path, "/webhooks/")
	app, rest, appFound := strings.Cut(suffix, "/")
	indexText, field, indexFound := strings.Cut(rest, "/")
	index, err := strconv.ParseUint(indexText, 10, 32)
	if !ok || !appFound || !indexFound || field != "idempotency_key" || err != nil ||
		run.Admitted == nil || run.Admitted.Fanout == "" || app == "developer-created" {
		return false
	}
	deliveries, ok := webhookGroups(run)[app].([]any)
	return ok && index < uint64(len(deliveries)) &&
		objectField(deliveries[index], "idempotency_key") == run.Admitted.Fanout
}

func unported(path string) bool {
	if path == "/conversation/apps_results" || path == "/conversation/folder_id" || path == "/webhooks/developer-created" || path == "/effects/other_vectors" || path == "/effects/python_vector_payload" {
		return true
	}
	for _, collection := range []string{"folders", "memory_items", "memory_evidence", "memory_commits", "memory_operations",
		"memory_outbox", "memory_source_replacements", "memory_state", "action_items", "goals"} {
		if strings.HasPrefix(path, "/derived_documents/users~1") && strings.Contains(path, "~1"+collection+"~1") {
			return true
		}
	}
	return false
}
