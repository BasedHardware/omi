package convwritestore

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Edit commits the card and Home receipts first. Python reads the card again for a star,
// while a sharing change publishes Redis hints only after the Firestore write.
func (s *Store) Edit(ctx context.Context, c apix.Call, e convwrite.Edit) (json.RawMessage, error) {
	if e.Changes != nil {
		return nil, s.changeRows(ctx, c, e)
	}
	uid := c.Tenant()
	version, _, err := s.readEdit(ctx, c, e.ID, false, false)
	if err != nil {
		return nil, err
	}
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		fields := map[string]any{"starred": e.Starred}
		switch {
		case e.Summary != nil:
			var updateErr error
			fields, updateErr = s.summary(tx, uid, e)
			if updateErr != nil {
				return updateErr
			}
		case e.Title != nil:
			fields = map[string]any{"structured.title": *e.Title, "user_title": *e.Title, "summary_due_at": nil}
		case e.Visibility != "":
			fields = map[string]any{"visibility": e.Visibility, "owner_uid": uid}
			if e.Visibility == "private" {
				fields["owner_uid"] = docstore.DeleteField
			}
		}
		return s.StageEdit(tx, uid, e.ID, fields, version)
	})
	if err != nil {
		return nil, err
	}
	if e.Title != nil || e.Summary != nil && e.AppID == nil {
		s.syncIndex(ctx, c, e.ID)
	}
	if e.Summary != nil {
		return nil, nil
	}
	if e.Visibility != "" {
		return nil, s.publish(ctx, c, e)
	}
	_, row, err := s.readEdit(ctx, c, e.ID, true, e.Title == nil)
	return row, err
}

func (s *Store) readEdit(ctx context.Context, c apix.Call, id string, render, hold bool) (time.Time, json.RawMessage, error) {
	var version time.Time
	var row json.RawMessage
	uid := c.Tenant()
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		version, row, err = s.ReadEdit(tx, uid, id, render, hold)
		return err
	})
	return version, row, err
}

func (s *Store) publish(ctx context.Context, c apix.Call, e convwrite.Edit) error {
	if err := c.Err(); err != nil {
		return err
	}
	key := "memories-visibility:" + e.ID
	op := "SADD"
	if e.Visibility == "private" {
		const removeHints = "redis.call('DEL',KEYS[1]); return redis.call('SREM',KEYS[2],ARGV[1])"
		if _, err := s.Redis.Do(ctx, "EVAL", removeHints, "2", key, "public-memories", e.ID); err != nil {
			return err
		}
		op = "SREM"
	} else if _, err := s.Redis.Do(ctx, "SET", key, c.Tenant(), "EX", "86400"); err != nil {
		return err
	}
	if err := c.Err(); err != nil {
		return err
	}
	_, err := s.Redis.Do(ctx, op, "public-memories", e.ID)
	return err
}

func (s *Store) summary(tx *docstore.Tx, uid string, e convwrite.Edit) (map[string]any, error) {
	ref, err := docstore.Doc("users", uid, "conversations", e.ID)
	if err != nil {
		return nil, err
	}
	var row map[string]any
	found, err := tx.Get(ref, &row)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, convwrite.ErrMissing
	}
	fields := map[string]any{"updated_at": s.Clock.Now().UTC()}
	if e.AppID != nil {
		entries, ok := row["apps_results"].([]any)
		if !ok {
			return nil, convwrite.ErrAppMissing
		}
		var target map[string]any
		for _, entry := range entries {
			if m, valid := entry.(map[string]any); valid && m["app_id"] == *e.AppID {
				if target != nil {
					return nil, convwrite.ErrAppAmbiguous
				}
				target = m
			}
		}
		if target == nil {
			return nil, convwrite.ErrAppMissing
		}
		target["content"] = *e.Summary
		fields["apps_results"] = entries
		return fields, nil
	}
	fields["structured.overview"] = *e.Summary
	fields["structured.sections"] = docstore.DeleteField
	fields["user_overview"] = nil
	if strings.TrimSpace(*e.Summary) != "" {
		fields["user_overview"] = *e.Summary
		fields["summary_due_at"] = nil
	} else if truthy(row["v3_native_manual_notes_visibility"]) {
		fields["v3_native_manual_notes_visibility"] = nil
		fields["v3_notes_written"] = false
		fields["summary_covers_through"] = nil
	}
	return fields, nil
}
