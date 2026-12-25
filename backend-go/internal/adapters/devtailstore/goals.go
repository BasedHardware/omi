package devtailstore

import (
	"context"
	"maps"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) goal(ctx context.Context, c apix.Call, w devtail.Change) (doc, error) {
	now := s.Clock.Now().UTC()
	if w.Method == create {
		w.ID = "goal_" + strings.ReplaceAll(uuid.NewString(), "-", "")[:12]
	}
	ref, err := rowRef(c.Tenant(), "goals", w.ID)
	if err != nil {
		return nil, err
	}
	var result doc
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		g, e := loadGoal(tx, owner, ref, w, now)
		if e != nil {
			return e
		}
		if w.Method == remove {
			g["status"], g["is_active"], g["ended_at"], g["focus_rank"] = "abandoned", false, now, nil
		} else {
			maps.Copy(g, w.Rows[0])
			if e = updateMetric(g, w); e != nil {
				return e
			}
		}
		if w.Progress {
			if e = progress(tx, owner, w.ID, g, now); e != nil {
				return e
			}
		}
		g["updated_at"] = now
		result = g
		if w.Method == create {
			return tx.Create(ref, g)
		}
		return tx.Set(ref, g)
	})
	if err != nil {
		return nil, err
	}
	if w.Method == remove {
		return success(), nil
	}
	return project(result, "id goal_id title desired_outcome why_it_matters success_criteria horizon_at status focus_rank metric source goal_type target_value current_value min_value max_value unit is_active created_at updated_at"), nil
}

func loadGoal(tx *docstore.Tx, owner string, ref docstore.Ref, w devtail.Change, now time.Time) (doc, error) {
	if w.Method != create {
		var row doc
		found, err := tx.Get(ref, &row)
		if err != nil {
			return nil, err
		}
		if !found {
			return nil, devtail.Refuse(404, "Goal not found")
		}
		row["id"], row["goal_id"] = w.ID, w.ID
		return row, nil
	}
	generation, err := taskGeneration(tx, owner)
	if err != nil {
		return nil, err
	}
	return doc{"id": w.ID,
		"goal_id":                  w.ID,
		"account_generation":       generation,
		"created_at":               now,
		"is_active":                true,
		"status":                   "background",
		"source":                   "user",
		"success_criteria":         []string{},
		"latest_progress_sequence": 0}, nil
}

func updateMetric(g doc, w devtail.Change) error {
	if g["desired_outcome"] == nil || g["desired_outcome"] == "" {
		g["desired_outcome"] = g["title"]
	}
	if w.Method == create && g["goal_type"] == nil && g["target_value"] == nil {
		maps.Copy(g, doc{"metric": nil, "goal_type": "scale", "current_value": 0.0, "target_value": 0.0, "min_value": 0.0, "max_value": 10.0})
		return nil
	}
	if w.Progress && g["metric"] == nil {
		g["goal_type"] = "numeric"
	}
	fields := w.Rows[0]
	if w.Method != create && !metricChanged(fields) {
		return nil
	}
	m := goals.LegacyMetric(g)
	if m == nil {
		return devtail.Refuse(422, "Invalid metric")
	}
	g["metric"], g["goal_type"] = m, m["type"]
	g["current_value"], g["target_value"] = m["current"], m["target"]
	if g["min_value"] == nil {
		g["min_value"] = 0.0
	}
	if g["max_value"] == nil {
		target, _ := goals.Number(m["target"])
		g["max_value"] = max(10, target)
	}
	return nil
}

func progress(tx *docstore.Tx, uid, id string, g doc, now time.Time) error {
	owner, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	var user doc
	if _, err = tx.Get(owner, &user); err != nil {
		return err
	}
	date := now.Format(time.DateOnly)
	if name := text(user["time_zone"]); name != "" && name != "Local" {
		if zone, e := time.LoadLocation(name); e == nil {
			date = now.In(zone).Format(time.DateOnly)
		}
	}
	eventID := "gpe_" + strings.ReplaceAll(uuid.NewString(), "-", "")
	event, err := docstore.Doc("users", uid, "goals", id, "events", eventID)
	if err != nil {
		return err
	}
	history, err := docstore.Doc("users", uid, "goals", id, "goal_history", date)
	if err != nil {
		return err
	}
	sequence, ok := g["latest_progress_sequence"].(int64)
	if !ok {
		sequence = 0
	}
	g["latest_progress_sequence"] = sequence + 1
	if err = tx.Create(event, doc{"event_id": eventID,
		"goal_id":       id,
		"sequence":      sequence + 1,
		"created_at":    now,
		"kind":          "metric_update",
		"summary":       "Metric updated",
		"metric":        g["metric"],
		"evidence_refs": []any{}}); err != nil {
		return err
	}
	return tx.Set(history, doc{"date": date, "value": g["current_value"], "recorded_at": now})
}

func taskGeneration(tx *docstore.Tx, owner string) (int64, error) {
	control, err := rowRef(owner, "task_intelligence_control", "state")
	if err != nil {
		return 0, err
	}
	var state doc
	if _, err = tx.Get(control, &state); err != nil {
		return 0, err
	}
	generation, ok := state["account_generation"].(int64)
	if !ok && state["account_generation"] != nil || generation < 0 {
		return 0, devtail.Refuse(409, "Invalid account generation")
	}
	return generation, nil
}

func metricChanged(d doc) bool {
	for _, key := range []string{"current_value", "target_value", "min_value", "max_value", "unit"} {
		if _, ok := d[key]; ok {
			return true
		}
	}
	return false
}
