package docstore

import (
	"context"

	"cloud.google.com/go/firestore"
)

// ReadSupportRecord confines pinned support reads to an exact document and
// fixed projection. Only feedback reports need the entire record.
func (s *Store) ReadSupportRecord(ctx context.Context, root, id string) (map[string]any, bool, error) {
	ref, err := Doc(root, id)
	if err != nil {
		return nil, false, err
	}
	q := s.client.Collection(root).Where(firestore.DocumentID, "==", s.client.Doc(ref.path)).Limit(1)
	switch root {
	case "legal_holds":
		q = q.Select("active", "issuer", "schema_version")
	case "supportData":
		q = q.Select("role", "expires_at")
	case "adminData":
		q = q.Select()
	case "feedback_events":
		q = q.Select("uid")
	case "feedback_reports": // The operator view consumes the complete report.
	default:
		return nil, false, ErrPath
	}
	docs, err := q.Documents(ctx).GetAll()
	if err != nil {
		return nil, false, classify(err)
	}
	if len(docs) == 0 {
		return nil, false, nil
	}
	return docs[0].Data(), true, nil
}

// FeedbackReportDates reads just the report index from the pinned store.
func (s *Store) FeedbackReportDates(ctx context.Context, limit int) ([]ScanRow, error) {
	return s.scanProjected(ctx, GroupScan{Collection: "feedback_reports", Fields: []string{"date"},
		Orders: []ScanOrder{{Field: "date", Descending: true}}, DocumentIDDescending: true, Limit: limit}, false)
}
