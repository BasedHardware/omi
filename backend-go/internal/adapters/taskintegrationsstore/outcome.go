package taskintegrationsstore

import (
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type subject struct{ kind, id string }

func (s *Store) authorizeOutcome(o ownerTx, input taskintegrations.Mutation) error {
	source, err := o.chain(input)
	if err != nil {
		return err
	}
	target := subject{taskintegrations.String(input.Body, "subject_kind"), taskintegrations.String(input.Body, "subject_id")}
	if target.kind != outcomeKind(taskintegrations.String(input.Body, "outcome_code")) {
		return taskintegrations.ErrConflict
	}

	if target == *source {
		return nil
	}
	if source.kind == "artifact" || source.kind == "decision" {
		return taskintegrations.ErrConflict
	}

	taskID, workstreams, err := s.destinations(o, *source, target)
	if err != nil {
		return err
	}
	switch {
	case target.kind == "task" && target.id == taskID,
		target.kind == "workstream" && slices.Contains(workstreams, target.id):
		return nil
	case target.kind == "artifact" && len(workstreams) != 0:
		if s.subjects == nil {
			return taskintegrations.ErrPeerUnavailable
		}
		for _, stream := range workstreams {
			exists, err := s.subjects.ArtifactExists(o.tx, o.uid, stream, target.id)
			if err != nil || exists {
				return err
			}
		}
	}
	return taskintegrations.ErrConflict
}

func (o ownerTx) chain(input taskintegrations.Mutation) (*subject, error) {
	parent, err := docstore.Doc("users", o.uid)
	if err != nil {
		return nil, err
	}
	query := docstore.GroupScan{
		Fields: []string{"feedback_subject_kind", "feedback_subject_id", "subject_kind", "subject_id"},
		Limit:  1,
		Filters: []docstore.Filter{
			{Field: "attribution_chain_id", Operator: "==", Value: input.Body["attribution_chain_id"]},
			{Field: "account_generation", Operator: "==", Value: input.Generation},
		},
	}
	for _, collection := range []string{interventions, feedback} {
		query.Collection = collection
		rows, err := o.tx.ScanChildren(parent, query)
		if err != nil {
			return nil, err
		}
		if len(rows) != 0 {
			row := rows[0].Fields
			return &subject{
				kind: preferredString(row, "feedback_subject_kind", "subject_kind"),
				id:   preferredString(row, "feedback_subject_id", "subject_id"),
			}, nil
		}
	}
	return nil, taskintegrations.ErrChain
}

func preferredString(doc taskintegrations.Document, primary, fallback string) string {
	if current := taskintegrations.String(doc, primary); current != "" {
		return current
	}
	return taskintegrations.String(doc, fallback)
}

func (s *Store) destinations(o ownerTx, source, target subject) (string, []string, error) {
	var taskID string
	var streams []string
	switch source.kind {
	case "candidate":
		if s.subjects == nil {
			return "", nil, taskintegrations.ErrPeerUnavailable
		}
		result, err := s.subjects.Candidate(o.tx, o.uid, source.id)
		if err != nil {
			return "", nil, err
		}
		taskID = result.TaskID
		if result.WorkstreamID != "" {
			streams = append(streams, result.WorkstreamID)
		}
	case "task":
		taskID = source.id
	case "workstream":
		streams = append(streams, source.id)
	}
	// A candidate can identify the target directly. Read its task only when
	// the workstream link can still change the authorization decision.
	directStream := target.kind == "workstream" && slices.Contains(streams, target.id)
	if taskID != "" && target.kind != "task" && !directStream {
		if s.subjects == nil {
			return "", nil, taskintegrations.ErrPeerUnavailable
		}
		stream, err := s.subjects.TaskWorkstream(o.tx, o.uid, taskID)
		if err != nil {
			return "", nil, err
		}
		if stream != "" && !slices.Contains(streams, stream) {
			streams = append(streams, stream)
		}
	}
	return taskID, streams, nil
}

func outcomeKind(code string) string {
	switch code {
	case "task_completed":
		return "task"
	case "artifact_approved", "artifact_delivered":
		return "artifact"
	case "decision_resolved":
		return "decision"
	case "agent_output_applied", "workstream_advanced":
		return "workstream"
	default:
		return ""
	}
}
