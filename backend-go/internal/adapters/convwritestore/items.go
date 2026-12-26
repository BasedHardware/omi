package convwritestore

import (
	"context"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) completeRows(ch *convwrite.Changes, rows []map[string]any, created string) {
	for i, idx := range ch.Indices {
		if idx < 0 || idx >= len(rows) {
			continue
		}
		row := rows[idx]
		if row["created_at"] == nil {
			row["created_at"] = created
		}
		s.tick(row, ch.Values[i])
	}
}

func (s *Store) tick(row map[string]any, done bool) {
	row["completed"] = done
	row["completed_at"] = nil
	if done {
		row["completed_at"] = s.Clock.Now().UTC()
	}
}

// A target_task_id names one mirror even if several tasks have identical text.
func (s *Store) mirrorTasks(ctx context.Context, c apix.Call, e convwrite.Edit, rows []map[string]any) {
	byDescription, err := s.TaskIDs(ctx, c, e.ID)
	if err != nil {
		return
	}
	ch := e.Changes
	if ch.Remove {
		for _, id := range byDescription[ch.Description] {
			if s.mirrorTask(ctx, c, id, true, false) != nil {
				return
			}
		}
		return
	}
	for i, idx := range ch.Indices {
		if idx < 0 || idx >= len(rows) {
			continue
		}
		row := rows[idx]
		ids := byDescription[descriptionText(row)]
		if linked, ok := row["target_task_id"].(string); ok && linked != "" {
			ids = []string{linked}
		}
		for _, id := range ids {
			if s.mirrorTask(ctx, c, id, false, ch.Values[i]) != nil {
				return
			}
		}
	}
}

func (s *Store) mirrorTask(ctx context.Context, c apix.Call, id string, remove, done bool) error {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "action_items", id)
	if err != nil {
		return err
	}
	var task map[string]any
	var changed bool
	settle := s.BeginTask(ctx, uid)
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		task, changed = nil, false
		found, e := tx.Get(ref, &task)
		if e != nil || !found {
			return e
		}
		if remove {
			changed = true
			return tx.Delete(ref)
		}
		updates := s.taskPatch(task, done)
		if len(updates) == 0 {
			return nil
		}
		changed = true
		return tx.Update(ref, updates)
	})
	if err == nil && task != nil && (remove || done) {
		s.followup(ctx, c, id, remove)
	}
	settle(ctx, err == nil && changed)
	if err != nil || task == nil {
		return err
	}
	if remove {
		if task["due_at"] != nil && task["completed"] != true && s.Reminder != nil {
			s.Reminder(ctx, c, id, reminderData(id, nil))
		}
		return nil
	}
	if changed {
		s.mirrorBack(ctx, c, id, task, done)
	}
	return s.remind(ctx, c, id)
}

func (s *Store) remind(ctx context.Context, c apix.Call, id string) error {
	if s.Reminder == nil {
		return nil
	}
	var latest map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		_, e := tx.Get([]string{"action_items", id}, &latest)
		return e
	})
	if err == nil && latest != nil {
		s.Reminder(ctx, c, id, reminderData(id, latest))
	}
	return err
}

func (s *Store) taskPatch(task map[string]any, done bool) map[string]any {
	changes := map[string]any{"status": "active"}
	s.tick(changes, done)
	if done {
		changes["status"] = "completed"
		if task["completed"] == true {
			changes["completed_at"] = task["completed_at"]
		}
	}
	_, hasTime := task["completed_at"]
	if !s.SkipNoopOff && hasTime && task["completed"] == done && task["status"] == changes["status"] && (done || task["completed_at"] == nil) {
		return nil
	}
	changes["updated_at"] = s.Clock.Now().UTC()
	return changes
}

func (s *Store) mirrorBack(ctx context.Context, c apix.Call, id string, task map[string]any, done bool) {
	uid := c.Tenant()
	cid, ok := task["conversation_id"].(string)
	if !ok || cid == "" {
		return
	}
	ref, err := docstore.Doc("users", uid, "conversations", cid)
	if err != nil {
		return
	}
	changed := false
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		changed = false
		var row map[string]any
		version, e := tx.GetVersion(ref, &row)
		if e != nil || version.IsZero() || row["recording"] == true || row["deleted"] == true {
			return e
		}
		structured, _ := asMap(row["structured"])
		items, _ := asList(structured["action_items"])
		changed = s.matchTask(items, id, task, done)
		if !changed {
			return nil
		}
		return s.StageEdit(tx, uid, cid, map[string]any{"structured.action_items": items, "user_action_items_revision": revision()}, version)
	})
	if err != nil {
		slog.WarnContext(ctx, "task completion mirror unavailable")
		return
	}
	if changed {
		s.invalidateStats(ctx, uid)
		s.syncIndex(ctx, c, cid)
	}
}

func (s *Store) matchTask(items []any, id string, task map[string]any, done bool) bool {
	changed := false
	for _, raw := range items {
		row, ok := asMap(raw)
		if !ok {
			continue
		}
		match := descriptionText(row) == descriptionText(task)
		if link, ok := row["target_task_id"].(string); ok && link != "" {
			match = link == id
		}
		if match && (row["completed"] == true) != done {
			s.tick(row, done)
			changed = true
		}
	}
	return changed
}

func reminderData(id string, row map[string]any) map[string]any {
	data := map[string]any{"type": "action_item_delete", "action_item_id": id}
	if row["completed"] == true || row["deleted"] == true || row["status"] != nil && row["status"] != "active" {
		return data
	}
	due := field(row["due_at"])
	if at, ok := row["due_at"].(time.Time); ok {
		due = taskDate(at)
	}
	if due != "" {
		data["type"] = "action_item_update"
		data["due_at"] = due
		data["description"] = descriptionText(row)
	}
	return data
}

func descriptionText(row map[string]any) string {
	if text, ok := row["description"].(string); ok {
		return text
	}
	return ""
}
