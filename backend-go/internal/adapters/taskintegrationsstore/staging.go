package taskintegrationsstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

// StagingSubjects reads fixture data within the admitted owner's transaction.
type StagingSubjects struct{}

// Candidate reads the fixture’s resolved task and workstream IDs.
func (StagingSubjects) Candidate(tx *docstore.Tx, uid, id string) (CandidateResult, error) {
	row, err := stagingSubject(tx, uid, "candidates", id)
	return CandidateResult{
		TaskID: taskintegrations.String(row, "result_task_id"), WorkstreamID: taskintegrations.String(row, "result_workstream_id"),
	}, err
}

// TaskWorkstream reads the fixture task’s workstream link.
func (StagingSubjects) TaskWorkstream(tx *docstore.Tx, uid, id string) (string, error) {
	row, err := stagingSubject(tx, uid, "action_items", id)
	return taskintegrations.String(row, "workstream_id"), err
}

// ArtifactExists checks the fixture workstream’s artifact reference.
func (StagingSubjects) ArtifactExists(tx *docstore.Tx, uid, workstream, artifact string) (bool, error) {
	row, err := stagingSubject(tx, uid, "workstreams", workstream, "artifact_refs", artifact)
	return row != nil, err
}

// OpenWorkstream checks the fixture workstream’s status and generation.
func (StagingSubjects) OpenWorkstream(tx *docstore.Tx, uid, id string, generation int64) (bool, error) {
	row, err := stagingSubject(tx, uid, "workstreams", id)
	stored := row["account_generation"]
	if _, present := row["account_generation"]; !present {
		stored = int64(0)
	}
	return row["status"] == "open" && stored == generation, err
}

func stagingSubject(tx *docstore.Tx, uid string, path ...string) (map[string]any, error) {
	ref, err := docstore.Doc("users", uid, path...)
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	exists, err := tx.Get(ref, &fields)
	if !exists || err != nil {
		return nil, err
	}
	if fields == nil {
		fields = map[string]any{}
	}
	return fields, nil
}
