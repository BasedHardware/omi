package convwritestore

import (
	"context"
	"encoding/json"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func revision() string { return strings.ReplaceAll(uuid.NewString(), "-", "") }

func (s *Store) changeRows(ctx context.Context, c apix.Call, e convwrite.Edit) error {
	version, raw, err := s.readEdit(ctx, c, e.ID, true, false)
	if err != nil {
		return err
	}
	var card struct {
		Created    string `json:"created_at"`
		Structured struct {
			Events []map[string]any `json:"events"`
			Items  []map[string]any `json:"action_items"`
		} `json:"structured"`
	}
	if err = json.Unmarshal(raw, &card); err != nil {
		return err
	}
	ch := e.Changes
	name, rows := "action_items", card.Structured.Items
	switch {
	case ch.Events:
		name, rows = "events", card.Structured.Events
		for i, idx := range ch.Indices {
			if idx >= 0 && idx < len(rows) {
				rows[idx]["created"] = ch.Values[i]
			}
		}
	case ch.Complete:
		s.completeRows(ch, rows, card.Created)
	case ch.Remove:
		rows = slices.DeleteFunc(rows, func(row map[string]any) bool { return row["description"] == ch.Description })
	case !renameFirst(rows, ch):
		return convwrite.ErrDescription
	}
	if rows == nil {
		rows = []map[string]any{}
	}
	if err = restoreTypes(rows); err != nil {
		return err
	}
	uid := c.Tenant()
	fields := map[string]any{"structured." + name: rows, "user_" + name + "_revision": revision()}
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error { return s.StageEdit(tx, uid, e.ID, fields, version) })
	if err != nil {
		return err
	}
	if c.Err() == nil {
		s.invalidateStats(ctx, uid)
	}
	s.syncIndex(ctx, c, e.ID)
	if ch.Remove || ch.Complete {
		s.mirrorTasks(ctx, c, e, rows)
	} else if !ch.Events {
		s.mirrorRename(ctx, c, e)
	}
	return nil
}

// Python mirrors all standalone matches after the first embedded match.
func (s *Store) mirrorRename(ctx context.Context, c apix.Call, e convwrite.Edit) {
	ids, err := s.TaskIDs(ctx, c, e.ID)
	if err != nil {
		return
	}
	uid := c.Tenant()
	for _, id := range ids[e.Changes.Old] {
		ref, err := docstore.Doc("users", uid, "action_items", id)
		if err != nil || c.Err() != nil {
			return
		}
		finish := s.BeginTask(ctx, uid)
		changed := false
		err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
			changed = false
			var task map[string]any
			ok, readErr := tx.Get(ref, &task)
			if readErr != nil || !ok || task["description"] == e.Changes.Description {
				return readErr
			}
			changed = true
			return tx.Update(ref, map[string]any{"description": e.Changes.Description, "updated_at": s.Clock.Now().UTC()})
		})
		finish(ctx, err == nil && changed)
		if err != nil {
			return
		}
	}
}

func restoreTypes(rows []map[string]any) error {
	for _, item := range rows {
		if n, ok := item["duration"].(float64); ok {
			item["duration"] = int64(n)
		}
		for _, key := range []string{"start", "created_at", "completed_at", "due_at", "updated_at"} {
			if str, ok := item[key].(string); ok {
				t, parseErr := time.Parse(time.RFC3339Nano, str)
				if parseErr != nil {
					return parseErr
				}
				item[key] = t
			}
		}
	}

	return nil
}

func (s *Store) invalidateStats(ctx context.Context, uid string) {
	if _, err := s.Redis.Do(ctx, "SET", "people_stats:v1:"+uid+":generation", revision(), "EX", "86400"); err != nil {
		return
	}
}

func renameFirst(rows []map[string]any, ch *convwrite.Changes) bool {
	for _, item := range rows {
		if item["description"] == ch.Old {
			item["description"] = ch.Description
			return true
		}
	}
	return false
}
