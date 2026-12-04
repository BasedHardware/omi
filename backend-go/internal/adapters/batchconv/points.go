package batchconv

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.ProjectionConversations = Store{}

// ReadConversations reads each requested document once per transaction attempt.
// A missing row retains its identity and has an empty revision.
func (s Store) ReadConversations(ctx context.Context, g queue.Guarded, authority batch.Authority, rows []batch.ConversationRow) ([]batch.ConversationDocument, error) {
	var result []batch.ConversationDocument
	err := s.fenced(ctx, g, authority.Owner.ID, func(r *Reader) error {
		var readErr error
		result, readErr = r.points(rows)
		return readErr
	})
	if err != nil {
		return nil, err
	}
	return result, nil
}

func (r *Reader) points(rows []batch.ConversationRow) ([]batch.ConversationDocument, error) {
	result := make([]batch.ConversationDocument, 0, len(rows))
	for _, row := range rows {
		doc, err := r.point(row)
		if err != nil {
			return nil, err
		}
		result = append(result, doc)
	}
	return result, nil
}

func (r *Reader) rowRef(row batch.ConversationRow) (docstore.Ref, error) {
	switch row.Collection {
	case "conversations", "deleted_conversations", "capture_coverage":
	case "sync_assignment":
		if row.ID != "recent" {
			if _, err := time.Parse(time.DateOnly, row.ID); err != nil {
				return docstore.Ref{}, ErrPlan
			}
		}
	default:
		return docstore.Ref{}, ErrPlan
	}
	return r.child(row.Collection, row.ID)
}

func (r *Reader) readRow(row batch.ConversationRow) (snapshot, error) {
	ref, err := r.rowRef(row)
	if err != nil {
		return snapshot{}, err
	}
	switch row.Collection {
	case "conversations":
		return r.conversation(row.ID)
	case "deleted_conversations":
		return r.read(ref, "utils.sync.assignment.tombstoned")
	case "sync_assignment":
		return r.read(ref, "utils.sync.assignment_index")
	default:
		return r.read(ref, "database.capture_coverage.read")
	}
}

func (r *Reader) validateReadSet(set batch.ConversationReadSet) error {
	if set.CandidateRevision != "" {
		if err := r.validateDiscovery(set.CandidateRevision); err != nil {
			return err
		}
	}
	for _, doc := range set.Documents {
		if slices.Contains([]string{"closest_candidate", "live_candidate", "candidate_lookup"}, doc.Row.Collection) {
			continue
		}
		row, err := r.readRow(doc.Row)
		if err != nil {
			return err
		}
		if !revisionMatches(doc.Revision, row.version) {
			return batch.ErrProjectionConflict
		}
	}
	return nil
}

func revisionMatches(witness string, version time.Time) bool {
	if version.IsZero() {
		return witness == ""
	}
	return witness == version.UTC().Format(time.RFC3339Nano)
}
