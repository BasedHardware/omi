package devapistore

import (
	"context"
	"errors"
	"math"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// GoalStore maps the shared goal operations to the legacy developer responses.
type GoalStore struct {
	Store goals.Store
	Begin func(context.Context, string) func(context.Context, bool)
}

func goalError(err error) error {
	if e, ok := errors.AsType[*apix.Error](err); ok {
		switch e.Status {
		case 404:
			return &apix.Error{Status: 404, Reason: developer.ReasonMissing, Detail: "Goal not found"}
		case 422:
			return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: e.Detail}
		}
	}
	return err
}

// Goals returns active goals oldest first and the inclusive list newest first.
func (g GoalStore) Goals(ctx context.Context, c apix.Call, limit int, inactive bool) ([]developer.Document, error) {
	v, err := g.Store.Read(ctx, c, goals.Read{Operation: goals.List, IncludeEnded: inactive})
	if err != nil {
		return nil, goalError(err)
	}
	rows, ok := v.([]goals.Document)
	if !ok {
		return nil, errors.New("unexpected goal store result")
	}
	if !inactive {
		slices.SortStableFunc(rows, func(a, b goals.Document) int {
			x, valid := a["created_at"].(time.Time)
			if !valid {
				return 0
			}
			y, valid := b["created_at"].(time.Time)
			if !valid {
				return 0
			}
			return x.Compare(y)
		})
	}
	return rows[:min(limit, len(rows))], nil
}

// Goal uses the released projection without event details.
func (g GoalStore) Goal(ctx context.Context, c apix.Call, id string) (developer.Document, error) {
	rows, err := g.Goals(ctx, c, math.MaxInt, true)
	if err != nil {
		return nil, err
	}
	for _, row := range rows {
		if row["id"] == id {
			return row, nil
		}
	}
	return nil, &apix.Error{Status: 404, Reason: developer.ReasonMissing, Detail: "Goal not found"}
}

// GoalHistory can return entries even when the parent is absent.
func (g GoalStore) GoalHistory(ctx context.Context, c apix.Call, id string, days int) ([]developer.Document, error) {
	v, err := g.Store.Read(ctx, c, goals.Read{Operation: goals.History, ID: id, Limit: days})
	if err != nil {
		return nil, goalError(err)
	}
	rows, ok := v.([]goals.Document)
	if !ok {
		return nil, errors.New("unexpected goal store result")
	}
	return rows, nil
}

// WriteGoal converts legacy metrics before the fenced goal mutation.
func (g GoalStore) WriteGoal(ctx context.Context, c apix.Call, op, id string, fields developer.Document) (developer.Document, error) {
	command := goals.Command(op)
	if command == goals.Create {
		fields["status"] = "background"
		fields["source"] = "user"
		fields["desired_outcome"] = strings.TrimSpace(textField(fields, "desired_outcome"))
		if fields["target_value"] != nil || fields["goal_type"] != nil {
			fields["metric"] = goals.LegacyMetric(fields)
		}
	}
	if command == goals.Patch || command == goals.Delete {
		if _, err := g.Store.Read(ctx, c, goals.Read{Operation: goals.Get, ID: id}); err != nil {
			return nil, goalError(err)
		}
		// Only the external list version rotates. A goal edit does not change task rows.
		release := g.Begin(ctx, c.Tenant())
		defer release(ctx, false)
	}
	result, err := g.Store.Write(ctx, c, goals.Write{Operation: command, ID: id, Fields: fields})
	return result, goalError(err)
}
