package main

import "strings"

var reviewedGoOnlyFields = []string{
	"finalization_engine", "finalization_owner_epoch",
	"go_sync_minimum_discarded", "go_sync_minimum_revision",
	"go_sync_inline_fanout_epoch", "go_sync_inline_fanout_revision",
	"go_empty_discard_fanout_epoch", "go_sync_empty_discard_home_revision",
}

func validateReviewedGoOnlyFields(diffs *[]difference, python, goRun *observation) {
	if python == nil || goRun == nil {
		return
	}
	if hasGoFenceMarker(goRun) {
		for _, field := range reviewedGoOnlyFields[:2] {
			if hasDocumentField(python.Document, field) {
				addDifference(diffs, "/python/conversation/"+field, "invalid_binding")
			}
		}
	}
	if hasGoMinimumFields(goRun) {
		for _, field := range reviewedGoOnlyFields[2:4] {
			if hasDocumentField(python.Document, field) {
				addDifference(diffs, "/python/conversation/"+field, "invalid_binding")
			}
		}
	}
	for _, field := range reviewedGoOnlyFields[4:] {
		if hasDocumentField(python.Document, field) {
			addDifference(diffs, "/python/conversation/"+field, "invalid_binding")
		}
	}
	if goRun.Admitted != nil && python.Admitted == nil {
		for _, field := range []string{"finalization_job_id", "fanout_key"} {
			if hasDocumentField(python.Document, field) {
				addDifference(diffs, "/python/conversation/"+field, "invalid_binding")
			}
		}
	}
}

func hasDocumentField(value any, field string) bool {
	doc, ok := value.(map[string]any)
	if !ok {
		return false
	}
	_, exists := doc[field]
	return exists
}

func validateGoFenceBinding(diffs *[]difference, side string, run *observation) {
	if run == nil || (!hasGoFenceMarker(run) && (run.Admitted == nil || run.Admitted.Engine != "go")) {
		return
	}
	if hasGoFenceMarker(run) && !goFenceBinds(run) {
		addDifference(diffs, side+"/conversation/finalization_engine", "invalid_binding")
	}
	for _, field := range []string{"finalization_engine", "finalization_owner_epoch", "finalization_revision"} {
		if !hasDocumentField(run.Document, field) {
			addDifference(diffs, side+"/conversation/"+field, "invalid_binding")
		}
	}
}

func hasGoFenceMarker(run *observation) bool {
	return run != nil && (documentField(run, "finalization_engine") != nil ||
		documentField(run, "finalization_owner_epoch") != nil)
}

func hasGoMinimumFields(run *observation) bool {
	return run != nil && (hasDocumentField(run.Document, "go_sync_minimum_discarded") ||
		hasDocumentField(run.Document, "go_sync_minimum_revision"))
}

func goFenceBinds(run *observation) bool {
	if run == nil || run.Admitted == nil || run.Admitted.Engine != "go" {
		return false
	}
	epoch, epochOK := integerValue(documentField(run, "finalization_owner_epoch"))
	revision, revisionOK := integerValue(documentField(run, "finalization_revision"))
	return documentField(run, "finalization_engine") == "go" && epochOK && epoch > 0 && epoch == run.Admitted.OwnerEpoch &&
		revisionOK && revision > 0 && revision == run.Admitted.Revision &&
		(documentField(run, "finalization_job_id") == run.Admitted.Job || unreadableFoldedStatusBinds(run))
}

func validateGoMinimumBinding(diffs *[]difference, side string, run *observation) {
	if run == nil || (!hasDocumentField(run.Document, "go_sync_minimum_discarded") && !hasDocumentField(run.Document, "go_sync_minimum_revision")) {
		return
	}
	if !goMinimumBinds(run) {
		addDifference(diffs, side+"/conversation/go_sync_minimum_revision", "invalid_binding")
	}
}

func goMinimumBinds(run *observation) bool {
	if run == nil || run.Admitted == nil {
		return false
	}
	discarded, discardedOK := documentField(run, "go_sync_minimum_discarded").(bool)
	revision, revisionOK := integerValue(documentField(run, "go_sync_minimum_revision"))
	syncRevision, syncRevisionOK := integerValue(documentField(run, "sync_content_revision"))
	return discardedOK && revisionOK && revision > 0 && syncRevisionOK && revision == syncRevision &&
		discarded == (documentField(run, "discarded") == true)
}

func approvedGoOnlyDifference(path string, python, goRun *observation) string {
	if python == nil || goRun == nil {
		return ""
	}
	if field, ok := strings.CutPrefix(path, "/conversation/"); ok {
		switch field {
		case "finalization_engine", "finalization_owner_epoch", "finalization_revision":
			if (hasGoFenceMarker(goRun) || (goRun.Admitted != nil && goRun.Admitted.Engine == "go")) && goFenceBinds(goRun) && !hasDocumentField(python.Document, field) {
				return "Go ownership fence fields bind to its admitted job; the Python row carries no Go fence metadata"
			}
		case "finalization_job_id":
			if !hasDocumentField(python.Document, field) && completedFoldedStatusBinds(goRun) {
				return "Platform 2026-12-03: completed Go binding serves the authenticated conversation finalization status"
			}
		case "fanout_key":
			if goAdmissionBinds(goRun) && !hasDocumentField(python.Document, field) {
				return "Go fanout key binds to its admitted queue job; the Python row carries no Go fanout key"
			}
			if admissionBinds(python) && goAdmissionBinds(goRun) {
				return "Python and Go fanout keys each bind to their own admitted queue job"
			}
		case "go_sync_minimum_discarded", "go_sync_minimum_revision":
			if goMinimumBinds(goRun) && !hasDocumentField(python.Document, field) {
				return "Go deterministic-minimum receipt binds to its own sync content revision and discarded outcome; the Python row carries no Go receipt"
			}
		case "go_sync_inline_fanout_epoch", "go_sync_inline_fanout_revision",
			"go_empty_discard_fanout_epoch", "go_sync_empty_discard_home_revision":
			if hasDocumentField(goRun.Document, field) && !hasDocumentField(python.Document, field) {
				return "go_coordination_stamp"
			}
		}
	}
	return ""
}

func goAdmissionBinds(run *observation) bool {
	if run == nil || run.Admitted == nil || run.Admitted.Job == "" || run.Admitted.Fanout == "" || run.QueueFanout != run.Admitted.Fanout {
		return false
	}
	return documentField(run, "finalization_job_id") == run.Admitted.Job && documentField(run, "fanout_key") == run.Admitted.Fanout
}

func admissionBinds(run *observation) bool {
	if run == nil || run.Admitted == nil || run.Admitted.Job == "" || run.Admitted.Fanout == "" || run.QueueFanout != run.Admitted.Fanout {
		return false
	}
	return documentField(run, "finalization_job_id") == run.Admitted.Job
}

// Mirror the completed Go fallback in the authenticated Python conversation
// status reader. Observation disposition alone does not prove a folded binding.
func completedFoldedStatusBinds(run *observation) bool {
	job, ok := documentField(run, "finalization_job_id").(string)
	return ok && foldedStatusBinds(run, job, "completed")
}

func foldedStatusBinds(run *observation, job, status string) bool {
	if job == "" || run.OwnerID == "" || run.ConversationID == "" ||
		documentField(run, "finalization_engine") != "go" ||
		documentField(run, "deleted") == true || documentField(run, "is_locked") == true {
		return false
	}
	custody, ok := documentField(run, "go_finalization_custody").(map[string]any)
	if !ok || custody["generation"] != "conversation_v1" || custody["job_id"] != job ||
		custody["uid"] != run.OwnerID || custody["conversation_id"] != run.ConversationID ||
		custody["processing_trigger"] != "sync_update" || custody["finalization_engine"] != "go" ||
		custody["status"] != status {
		return false
	}
	epoch, epochOK := integerValue(documentField(run, "finalization_owner_epoch"))
	revision, revisionOK := integerValue(documentField(run, "finalization_revision"))
	custodyEpoch, custodyEpochOK := integerValue(custody["finalization_owner_epoch"])
	custodyRevision, custodyRevisionOK := integerValue(custody["finalization_revision"])
	return epochOK && epoch > 0 && revisionOK && revision > 0 &&
		custodyEpochOK && custodyEpoch == epoch && custodyRevisionOK && custodyRevision == revision
}
