package goalstore

import (
	"context"
	"errors"
	"maps"
	"math"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Goals preserves the legacy developer ordering. Storage validation precedes
// pagination, while response validation follows it.
func (s *Store) Goals(ctx context.Context, c apix.Call, limit int, inactive bool) ([]goals.Document, error) {
	rows, err := s.docs.ListDeveloperGoalsUnfenced(ctx, c, inactive, "", 0)
	if err != nil {
		return nil, err
	}
	list := make([]goals.Document, 0, len(rows))
	for _, row := range rows {
		if v := row.Fields["success_criteria"]; v != nil {
			if _, ok := v.([]any); !ok {
				continue
			}
		}
		g := normalized(rowID(row), row.Fields)
		if inactive || g["is_active"] == true {
			list = append(list, g)
		}
	}
	slices.SortStableFunc(list, func(a, b goals.Document) int {
		if inactive {
			return compareCreated(b, a)
		}
		return compareCreated(a, b)
	})
	now := s.clock.Now().UTC()
	out := make([]goals.Document, 0, min(limit, len(list)))
	for _, g := range list[:min(limit, len(list))] {
		if validDeveloperGoal(g) {
			out = append(out, goalResponse(g, now))
		}
	}
	return out, nil
}

func validDeveloperGoal(g goals.Document) bool {
	criteria, valid := g["success_criteria"].([]any)
	if !valid {
		return false
	}
	for _, v := range criteria {
		if _, ok := v.(string); !ok {
			return false
		}
	}
	for _, key := range []string{"why_it_matters", "unit", "goal_type"} {
		if _, ok := g[key].(string); !ok && g[key] != nil {
			return false
		}
	}
	if v := g["focus_rank"]; v != nil {
		n, ok := goals.Number(v)
		if !ok || n != float64(int64(n)) {
			return false
		}
		g["focus_rank"] = int64(n)
	}
	if v := g["horizon_at"]; v != nil {
		t, ok := goals.DateTime(v)
		if !ok {
			return false
		}
		g["horizon_at"] = t
	}
	return true
}

// Goal follows Python's uncached, inclusive list lookup.
func (s *Store) Goal(ctx context.Context, c apix.Call, id string) (goals.Document, error) {
	list, err := s.Goals(ctx, c, math.MaxInt, true)
	if err != nil {
		return nil, err
	}
	for _, row := range list {
		if row["id"] == id {
			return row, nil
		}
	}
	return nil, developerMissing()
}

// GoalHistory returns newest first, including orphaned entries.
func (s *Store) GoalHistory(ctx context.Context, c apix.Call, id string, days int) ([]goals.Document, error) {
	rows, err := s.docs.ListDeveloperGoalsUnfenced(ctx, c, false, id, days)
	if err != nil {
		return nil, err
	}
	now := s.clock.Now().UTC()
	out := make([]goals.Document, 0, len(rows))
	for _, row := range rows {
		f := row.Fields
		if _, ok := f["value"].(bool); ok {
			f["value"] = nil
		}
		out = append(out, goals.Document{"date": text(f["date"]), "value": number(f["value"], 0), "recorded_at": stamp(f["recorded_at"], now)})
	}
	return out, nil
}

// WriteGoal keeps the initial existence check so missing goals do not
// rotate the external list ticket. Progress rechecks the goal in the journal
// transaction. An edit pins the initial version in the fenced commit.
func (s *Store) WriteGoal(ctx context.Context, c apix.Call, op, id string, fields goals.Document) (goals.Document, error) {
	ref, err := goalRef(c.Tenant(), id)
	if err != nil {
		return nil, developerMissing()
	}
	snap, err := s.docs.DeveloperGoalVersion(ctx, c, id)
	if err != nil {
		return nil, err
	}
	if !snap.Exists {
		return nil, developerMissing()
	}
	if raw := snap.Fields["success_criteria"]; raw != nil {
		if _, ok := raw.([]any); !ok {
			return nil, invalidGoal()
		}
	}
	w := goals.Write{ID: id, Operation: goals.Command(op), Fields: fields}
	if w.Operation == goals.Progress {
		result, writeErr := s.Write(ctx, c, w)
		if e, ok := errors.AsType[*apix.Error](writeErr); ok && e.Status == 404 {
			return nil, developerMissing()
		}
		if writeErr == nil && !validDeveloperGoal(result) {
			return nil, invalidGoal()
		}
		return result, writeErr
	}
	if w.Operation != goals.Patch || snap.UpdateTime.IsZero() {
		return nil, docstore.ErrPath
	}
	patch, err := goalPatch(snap.Fields, fields)
	if err != nil {
		return nil, invalidGoal()
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	patch["updated_at"] = now
	release := s.cache.Begin(ctx, c.Tenant())
	defer release(ctx, false)
	err = s.docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		return tx.UpdateAtVersion(ref, patch, snap.UpdateTime)
	})
	if err != nil {
		return nil, err
	}
	maps.Copy(snap.Fields, patch)
	result := normalized(id, snap.Fields)
	if !validDeveloperGoal(result) {
		return nil, invalidGoal()
	}
	return goalResponse(result, now), nil
}

func invalidGoal() error {
	return goals.Refuse(500, apix.ReasonInvalidRequest, "Invalid goal")
}

func developerMissing() *apix.Error {
	return &apix.Error{Status: 404, Reason: "developer_read_missing", Detail: "Goal not found"}
}
