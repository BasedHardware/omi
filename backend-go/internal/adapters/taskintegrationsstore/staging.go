package taskintegrationsstore

import (
	"bytes"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	if err != nil || stored != generation || row["status"] != "open" || row["workstream_id"] != id {
		return false, err
	}
	// Match Python's extra-forbid Workstream reader without another document read.
	delete(row, "account_generation")
	raw, err := json.Marshal(row)
	if err != nil {
		return false, err
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	var stream workstreams.Workstream
	return decoder.Decode(&stream) == nil && stream.Valid(), nil
}

func stagingSubject(tx *docstore.Tx, uid string, path ...string) (map[string]any, error) {
	ref, err := docstore.Doc("users", uid, path...)
	if err != nil {
		return nil, err
	}
	return get(tx, ref)
}
