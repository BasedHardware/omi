package docstore

import (
	"context"
	"crypto/sha256"
	"fmt"

	"cloud.google.com/go/firestore"
)

// HeldManifest reads only the local replay list projection. The index and the
// current ownership/state check share one strongly consistent snapshot. On a
// nonempty page the same snapshot must also allow access to the account.
// N + 1 reads for N > 0, versus Python's N index rows and N job rereads.
// No audio, object locator, transcript or commit capability crosses this port.
func (s *Store) HeldManifest(ctx context.Context, live Live, stage string, limit int, capture float64, segment string) ([]ScanRow, error) {
	owner := live.Tenant()
	marker, err := Doc(MarkerCollection, owner)
	if err != nil || (stage != "prod" && stage != "dev") || limit < 1 || limit > 100 {
		return nil, ErrPath
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	q := s.client.Collection("batch_pipeline_"+stage+"_jobs").
		Where("state", "==", "allowance_held").Where("owner_key", "==", fmt.Sprintf("%x", sha256.Sum256([]byte(owner)))).
		OrderBy("capture_at", firestore.Asc).OrderBy("segment_id", firestore.Asc).
		Select("owner_id", "state", "capture_at", "duration_seconds", "policy.source_role", "projection_binding.record_origin", "projection_binding.language", "projection_binding.job_id", "overflow_language", "conversation_id", "local_replay_refused_at").Limit(limit)
	if segment != "" {
		q = q.StartAfter(capture, segment)
	}
	var rows []ScanRow
	err = s.client.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		docs, e := tx.Documents(q).GetAll()
		if e != nil {
			return e
		}
		if len(docs) == 0 {
			return live.Err()
		}
		view := Tx{store: s, tx: tx, owner: owner}
		var deletion map[string]any
		exists, e := view.Get(marker, &deletion)
		if e != nil {
			return e
		}
		if Blocks(exists, deletion[markerStatusField]) {
			return ErrOwnerDeleting
		}
		rows = heldRows(docs, owner)
		return live.Err()
	}, firestore.ReadOnly, firestore.MaxAttempts(1))
	if err != nil {
		return nil, classify(err)
	}
	return rows, nil
}

func heldRows(docs []*firestore.DocumentSnapshot, owner string) []ScanRow {
	// Keep the raw page length for the continuation rule, but never emit
	// another owner's fields, even if the indexed owner_key is corrupt.
	rows := make([]ScanRow, len(docs))
	for i, d := range docs {
		fields := d.Data()
		if fields["owner_id"] == owner && fields["state"] == "allowance_held" {
			rows[i] = ScanRow{Path: d.Ref.ID, Fields: fields}
		}
	}
	return rows
}
