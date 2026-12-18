package main

import "strings"

const unreadableReplayCase = "unreadable-ciphertext-dead-letters"

// Validate the nested terminal binding against both the admission and the
// managed queue outcome. A present top-level binding must still match.
func unreadableFoldedStatusBinds(run *observation) bool {
	admitted := run.Admitted
	if admitted == nil || admitted.Engine != "go" || run.Status != "failure" ||
		hasDocumentField(run.Document, "finalization_job_id") ||
		documentField(run, "status") != "completed" || documentField(run, "finalization_status") != "dead_letter" ||
		documentField(run, "is_deleted") == true {
		return false
	}
	custody := documentField(run, "go_finalization_custody")
	queueJob := run.GoEvidence["job"]
	epoch, _ := integerValue(documentField(run, "finalization_owner_epoch"))
	revision, _ := integerValue(documentField(run, "finalization_revision"))
	const cause = "conversation_unreadable"
	return admitted.OwnerEpoch == epoch && admitted.Revision == revision &&
		foldedStatusBinds(run, admitted.Job, "dead_letter") &&
		objectField(custody, "terminal_outcome") == "failure" && objectField(custody, "last_failure_code") == cause &&
		objectField(queueJob, "state") == "dead_letter" && objectField(queueJob, "outcome") == "failure" &&
		objectField(queueJob, "cause") == cause
}

func markUnreadableTerminalConsequences(entry *caseReport, python, goRun *observation) {
	if entry.Name != unreadableReplayCase || python.Status != "parked" || goRun.Status != "failure" ||
		len(python.ProviderCalls) != 0 || len(goRun.ProviderCalls) != 0 {
		return
	}
	job, ok := goRun.GoEvidence["job"].(map[string]any)
	if !ok {
		return
	}
	const cause = "conversation_unreadable"
	pythonCiphertext, pythonCiphertextOK := documentField(python, "transcript_segments").(string)
	goCiphertext, goCiphertextOK := documentField(goRun, "transcript_segments").(string)
	if job["state"] != "dead_letter" || job["cause"] != cause ||
		documentField(goRun, "finalization_status") != "dead_letter" ||
		!pythonCiphertextOK || !goCiphertextOK || pythonCiphertext == "" || pythonCiphertext != goCiphertext {
		return
	}
	terminalPaths := map[string]string{
		"/status":                           "different_value",
		"/conversation/finalization_status": "missing_in_python",
		"/go/admitted":                      "invalid_binding",
	}
	for path, value := range python.Derived {
		row, ok := value.(map[string]any)
		if !ok {
			continue
		}
		if strings.HasPrefix(path, "sync_reprocess_outbox/") && row["uid"] == goRun.OwnerID &&
			row["conversation_id"] == goRun.ConversationID && row["age_gate_parked"] == true {
			terminalPaths["/derived_documents/"+escapePointer(path)] = "missing_in_go"
		}
	}
	attention := "users/" + goRun.OwnerID + "/processing_attention_items/conv-summary:" + goRun.ConversationID + ":"
	hasAttention := false
	for path, value := range goRun.Derived {
		if strings.HasPrefix(path, attention) && value != nil {
			hasAttention = true
		}
		row, ok := value.(map[string]any)
		if !ok {
			continue
		}
		if strings.HasPrefix(path, attention) && row["failure_code"] == cause {
			terminalPaths["/derived_documents/"+escapePointer(path)] = "missing_in_python"
		}
	}
	privacy, operations := python.BatchPrivacy, python.Cost.Firestore
	if privacy != nil && !privacy.Seed.Exists && !privacy.Final.Exists && privacyStateMatchesSeed(python) &&
		python.PythonRetry != nil && operations.BatchPrivacyDocumentReads == python.PythonRetry.CallbackPending &&
		operations.BatchPrivacyDocumentWrites == 0 && operations.BatchPrivacyDocumentDeletes == 0 {
		privacyPath := "/python/derived_documents/" + escapePointer(batchPrivacyDocumentPath(python.OwnerID))
		terminalPaths["/python/batch_pipeline_privacy/final"] = "missing_document"
		terminalPaths["/python/batch_pipeline_privacy/final_snapshot"] = "invalid_binding"
		terminalPaths[privacyPath+"/memo_schema"] = "missing_evidence"
		terminalPaths[privacyPath+"/memo_token"] = "invalid_binding"
	}
	for i := range entry.Differences {
		diff := &entry.Differences[i]
		if diff.Kind == "missing_in_python" && diff.Reason == "" {
			switch {
			case diff.Path == "/conversation/finalization_status" && !hasAttention &&
				unreadableStatusHasRollbackShape(python, goRun):
				diff.Reason = "01a23a40-d890-769d-a794-08cb8d511a84: unreadable sync terminal status with a rollback-safe parked outbox"
			case unreadableParkedSummaryMarker(diff.Path, python, goRun):
				diff.Reason = "01a23a40-d890-769d-a794-08cb8d511a84: unreadable terminal parking clears the inactive summary lease marker"
			}
		}
		diff.UnreadableTerminalConsequence = terminalPaths[diff.Path] == diff.Kind
	}
}

// S157 applies to the terminal conversation and parked outbox shape exercised by the Python handback witness.
func unreadableStatusHasRollbackShape(python, goRun *observation) bool {
	if documentField(goRun, "status") != "completed" || python.QueueFanout != "" || goRun.QueueFanout != "" {
		return false
	}
	for path, value := range goRun.Derived {
		goRow, goOK := value.(map[string]any)
		pyRow, pyOK := python.Derived[path].(map[string]any)
		if strings.HasPrefix(path, "sync_reprocess_outbox/") && goOK && pyOK &&
			boundParkedOutboxRow(goRow, goRun) && boundParkedOutboxRow(pyRow, python) &&
			goRow["finalization_owner_parked"] == true && pyRow["age_gate_parked"] == true {
			return true
		}
	}
	return false
}

func unreadableParkedSummaryMarker(path string, python, goRun *observation) bool {
	id, ok := strings.CutPrefix(path, settledOutboxPathPrefix)
	if !ok {
		return false
	}
	id, ok = strings.CutSuffix(id, "/summary_seen_by")
	if !ok || id == "" || python.QueueFanout != "" || goRun.QueueFanout != "" {
		return false
	}
	key := "sync_reprocess_outbox/" + id
	pyRow, pyOK := python.Derived[key].(map[string]any)
	goRow, goOK := goRun.Derived[key].(map[string]any)
	if !pyOK || !goOK || !boundParkedOutboxRow(pyRow, python) || !boundParkedOutboxRow(goRow, goRun) {
		return false
	}
	_, pyMarker := pyRow["summary_seen_by"]
	goValue, goMarker := goRow["summary_seen_by"]
	return pyRow["age_gate_parked"] == true && goRow["finalization_owner_parked"] == true &&
		!pyMarker && goMarker && goValue == nil
}

func boundParkedOutboxRow(row map[string]any, run *observation) bool {
	owner, ownerPresent := row["owner"]
	return run.OwnerID != "" && run.ConversationID != "" &&
		row["uid"] == run.OwnerID && row["conversation_id"] == run.ConversationID &&
		row["dormant"] == true && ownerPresent && owner == nil && inactiveOutboxLease(row["lease_until"])
}
