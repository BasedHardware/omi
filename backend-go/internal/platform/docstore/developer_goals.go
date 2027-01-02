package docstore

import (
	"context"

	"cloud.google.com/go/firestore"
)

// ListDeveloperGoalsUnfenced runs one display query after GateEnforced. A nonzero
// days selects the history subcollection even when the parent no longer exists.
// Results must never authorize mutations.
func (s *Store) ListDeveloperGoalsUnfenced(ctx context.Context, live Live, inactive bool, id string, days int) ([]ScanRow, error) {
	root, err := Doc("users", live.Tenant())
	if err != nil {
		return nil, err
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	goals := s.client.Doc(root.path).Collection("goals")
	var q firestore.Query
	if days != 0 {
		if days < 1 || days > 365 || !validSegment(id) {
			return nil, ErrPath
		}
		q = goals.Doc(id).Collection("goal_history").Select("date", "value", "recorded_at").OrderBy("date", firestore.Desc).Limit(days)
	} else {
		q = goals.Select("title", "desired_outcome", "why_it_matters", "success_criteria", "horizon_at", "status", "focus_rank", "metric", "source", "created_at", "updated_at", "goal_type", "target_value", "current_value", "min_value", "max_value", "unit", "is_active")
		if !inactive {
			q = q.Where("is_active", "==", true)
		}
	}
	docs, err := q.Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	rows := make([]ScanRow, 0, len(docs))
	for _, doc := range docs {
		rows = append(rows, ScanRow{Path: doc.Ref.Path, Fields: doc.Data()})
	}
	return rows, nil
}

// DeveloperGoalVersion reads the prior version for a conditional edit. The
// caller still has to run Fenced and check the version at commit.
func (s *Store) DeveloperGoalVersion(ctx context.Context, live Live, id string) (Snapshot, error) {
	ref, err := Doc("users", live.Tenant(), "goals", id)
	if err != nil {
		return Snapshot{}, err
	}
	if err = live.Err(); err != nil {
		return Snapshot{}, err
	}
	rows, err := (&Reader{client: s.client}).Lookup(ctx, []Ref{ref})
	if err != nil {
		return Snapshot{}, err
	}
	return rows[0], live.Err()
}
