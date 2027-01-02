package taskintegrationsstore

import (
	"bytes"
	"encoding/json"
	"regexp"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Subjects reads the attribution chain within the admitted owner's transaction.
type Subjects struct{}

// Candidate reads the candidate’s resolved task and workstream IDs.
func (Subjects) Candidate(tx *docstore.Tx, uid, id string) (CandidateResult, error) {
	row, err := linkedSubject(tx, uid, "candidates", id)
	return CandidateResult{
		TaskID: taskintegrations.String(row, "result_task_id"), WorkstreamID: taskintegrations.String(row, "result_workstream_id"),
	}, err
}

// TaskWorkstream reads the task’s workstream link.
func (Subjects) TaskWorkstream(tx *docstore.Tx, uid, id string) (string, error) {
	row, err := linkedSubject(tx, uid, "action_items", id)
	return taskintegrations.String(row, "workstream_id"), err
}

// ArtifactExists checks the workstream’s artifact reference.
func (Subjects) ArtifactExists(tx *docstore.Tx, uid, workstream, artifact string) (bool, error) {
	row, err := linkedSubject(tx, uid, "workstreams", workstream, "artifact_refs", artifact)
	return row != nil, err
}

// OpenWorkstream checks the workstream’s status and generation.
func (Subjects) OpenWorkstream(tx *docstore.Tx, uid, id string, generation int64) (bool, error) {
	row, err := linkedSubject(tx, uid, "workstreams", id)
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
	var stream linkedStream
	return decoder.Decode(&stream) == nil && stream.valid(), nil
}

func linkedSubject(tx *docstore.Tx, uid string, path ...string) (map[string]any, error) {
	ref, err := docstore.Doc("users", uid, path...)
	if err != nil {
		return nil, err
	}
	return get(tx, ref)
}

type linkedStream struct {
	ID           string     `json:"workstream_id"`
	GoalID       *string    `json:"goal_id"`
	Title        string     `json:"title"`
	Objective    string     `json:"objective"`
	Status       string     `json:"status"`
	Summary      string     `json:"current_state_summary"`
	NextReview   *time.Time `json:"next_review_at"`
	LastProgress *time.Time `json:"last_meaningful_progress_at"`
	Sequence     int64      `json:"latest_event_sequence"`
	CreatedAt    time.Time  `json:"created_at"`
	UpdatedAt    time.Time  `json:"updated_at"`
}

func (w linkedStream) valid() bool {
	id := regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`)
	return id.MatchString(w.ID) && (w.GoalID == nil || id.MatchString(*w.GoalID)) &&
		w.Title != "" && utf8.RuneCountInString(w.Title) <= 256 && w.Objective != "" && utf8.RuneCountInString(w.Objective) <= 2048 &&
		utf8.RuneCountInString(w.Summary) <= 4000 && w.Sequence >= 0 && !w.CreatedAt.IsZero() && !w.UpdatedAt.IsZero()
}
