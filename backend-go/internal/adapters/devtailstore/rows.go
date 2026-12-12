package devtailstore

import (
	"context"
	"maps"
	"strconv"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func rowRef(uid, resource, id string) (docstore.Ref, error) {
	if resource == "memories" {
		resource = "memory_items"
	}
	return docstore.Doc("users", uid, resource, id)
}

func (s *Store) check(ctx context.Context, c apix.Call, memory, write bool) error {
	principal := c.Principal()
	return s.Docs.FencedRead(ctx, c, principal.Tenant, func(tx *docstore.Tx) error {
		if memory {
			return authorize(tx, principal, write)
		}
		return nil
	})
}

func (s *Store) createRows(ctx context.Context, c apix.Call, w devtail.Change) (doc, error) {
	memory := w.Resource == "memories"
	if memory {
		if err := s.check(ctx, c, true, true); err != nil {
			return nil, err
		}
	}
	rows, err := s.prepare(ctx, c, w, memory)
	if err != nil {
		return nil, err
	}
	principal := c.Principal()
	err = s.Docs.Fenced(ctx, c, principal.Tenant, func(tx *docstore.Tx) error {
		if memory {
			if e := authorize(tx, principal, true); e != nil {
				return e
			}
		}
		return insert(tx, principal.Tenant, w.Resource, rows)
	})
	if err != nil {
		return nil, err
	}
	if len(rows) > 0 {
		if err = s.afterCreate(ctx, c, rows, memory); err != nil {
			return nil, err
		}
	}
	for i, row := range rows {
		rows[i] = response(row, memory)
	}
	if w.Batch {
		return doc{w.Resource: rows, "created_count": len(rows)}, nil
	}
	return rows[0], nil
}

func initializeMemory(row doc, uid, id string, now time.Time) {
	if row["visibility"] == nil {
		row["visibility"] = "private"
	}
	if row["tags"] == nil {
		row["tags"] = []string{}
	}
	maps.Copy(row, doc{"id": id,
		"memory_id":          id,
		"uid":                uid,
		"manually_added":     true,
		"captured_at":        now,
		"user_asserted":      true,
		"tier":               "long_term",
		"status":             "active",
		"processing_state":   "processed",
		"source_state":       "active",
		"version":            1,
		"item_revision":      1,
		"evidence":           []any{},
		"sensitivity_labels": []string{},
		"promotion":          project(row, "category tags")})
}

func completion(fields doc, now time.Time) {
	if v, ok := fields["completed"].(bool); ok {
		fields["completed_at"] = nil
		if v {
			fields["completed_at"] = now
		}
	}
}

func response(d doc, memory bool) doc {
	if memory {
		out := project(d, "id content category visibility tags created_at updated_at manually_added")
		maps.Copy(out, project(nested(d, "promotion"), "category tags"))
		if out["created_at"] == nil {
			out["created_at"] = d["captured_at"]
		}
		if out["manually_added"] == nil {
			out["manually_added"] = d["user_asserted"]
		}
		return out
	}
	return project(d, "id description completed due_at completed_at conversation_id created_at updated_at")
}

func (s *Store) afterCreate(ctx context.Context, c apix.Call, rows []doc, memory bool) error {
	if err := c.Err(); err != nil {
		return err
	}
	if memory {
		ids := make([]string, 0, len(rows))
		public := false
		for _, row := range rows {
			ids = append(ids, text(row["id"]))
			public = public || row["visibility"] == "public"
		}
		return s.Memories.Capture(ctx, c, c.Operation("capture"), ids, public)
	}
	if err := s.invalidate(ctx, c); err != nil {
		return err
	}
	for _, row := range rows {
		if row["due_at"] != nil {
			if err := s.notify(ctx, c, row, false); err != nil {
				return err
			}
		}
	}
	return nil
}

func (s *Store) invalidate(ctx context.Context, c apix.Call) error {
	const script = "redis.call('INCR',KEYS[1]); return redis.call('EXPIRE',KEYS[1],604800)"
	_, err := s.Redis.Do(ctx, "EVAL", script, "1", "ail:ver:"+c.Tenant())
	return err
}

func (s *Store) notify(ctx context.Context, c apix.Call, d doc, deleted bool) error {
	if err := c.Err(); err != nil {
		return err
	}
	r := Reminder{ID: text(d["id"]), Completed: deleted || d["completed"] == true, Deleted: deleted}
	if !deleted {
		r.Description, r.Status = text(d["description"]), text(d["status"])
		if t, ok := d["due_at"].(time.Time); ok {
			r.Due = &t
		}
	}
	return s.Notifications.Sync(ctx, c, c.Operation("reminder-"+r.ID), r)
}

func (s *Store) edit(ctx context.Context, c apix.Call, w devtail.Change) (doc, error) {
	ref, err := rowRef(c.Tenant(), w.Resource, w.ID)
	if err != nil {
		return nil, err
	}
	memory := w.Resource == "memories"
	var result doc
	now := s.Clock.Now().UTC()
	principal := c.Principal()
	err = s.Docs.Fenced(ctx, c, principal.Tenant, func(tx *docstore.Tx) error {
		if memory {
			if e := authorize(tx, principal, true); e != nil {
				return e
			}
		}
		var row doc
		_, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		if memory {
			result, e = editMemory(tx, ref, row, w, now)
			return e
		}
		result = row
		return editAction(tx, ref, row, w, now)
	})
	if err != nil {
		return nil, err
	}
	if !memory {
		if err = s.invalidate(ctx, c); err != nil {
			return nil, err
		}
		if err = s.notify(ctx, c, result, w.Method == remove); err != nil {
			return nil, err
		}
	}
	if w.Method == remove {
		return success(), nil
	}
	return response(result, memory), nil
}

func editMemory(tx *docstore.Tx, ref docstore.Ref, row doc, w devtail.Change, now time.Time) (doc, error) {
	if row == nil || row["status"] == "tombstoned" {
		if w.Method == remove {
			return success(), nil
		}
		return nil, devtail.Refuse(404, "Memory not found")
	}
	if w.Method == remove {
		tomb := doc{"memory_id": w.ID, "uid": row["uid"], "status": "tombstoned", "source_state": "tombstoned", "updated_at": now}
		return success(), tx.Set(ref, tomb)
	}
	if !eligible(row) {
		return nil, devtail.Refuse(404, "Memory not found")
	}
	row["id"] = w.ID
	maps.Copy(row, w.Rows[0])
	promotion := nested(row, "promotion")
	if promotion == nil {
		promotion = doc{}
	}
	for _, k := range []string{"category", "tags"} {
		if value, ok := w.Rows[0][k]; ok {
			promotion[k] = value
		}
	}
	revision, ok := row["item_revision"].(int64)
	if !ok {
		revision = 1
	}
	row["item_revision"], row["updated_at"], row["promotion"] = revision+1, now, promotion
	return row, tx.Set(ref, row)
}

func eligible(d doc) bool {
	return d["status"] == "active" &&
		d["source_state"] == "active" &&
		d["processing_state"] == "processed" &&
		(d["tier"] == "short_term" || d["tier"] == "long_term") &&
		d["is_locked"] != true &&
		nested(d, "promotion")["is_locked"] != true
}

func (s *Store) prepare(ctx context.Context, c apix.Call, w devtail.Change, memory bool) ([]doc, error) {
	rows := make([]doc, 0, len(w.Rows))
	for i, input := range w.Rows {
		row := maps.Clone(input)
		now := s.Clock.Now().UTC()
		row["created_at"], row["updated_at"] = now, now
		id := uuid.NewString()
		if memory {
			if row["category"] == nil {
				category, err := s.Memories.Category(ctx, c, c.Operation("category-"+strconv.Itoa(i)), text(row["content"]))
				if err != nil {
					return nil, err
				}
				row["category"] = category
			}
			initializeMemory(row, c.Tenant(), id, now)
		} else {
			row["id"], row["conversation_id"] = id, nil
			if row["completed"] == nil {
				row["completed"] = false
			}
			completion(row, now)
		}
		rows = append(rows, row)
	}
	return rows, nil
}

func editAction(tx *docstore.Tx, ref docstore.Ref, row doc, w devtail.Change, now time.Time) error {
	if row == nil || row["deleted"] == true {
		return devtail.Refuse(404, "Action item not found")
	}
	if row["is_locked"] == true {
		return devtail.Refuse(402, "A paid plan is required to access this action item.")
	}
	row["id"] = w.ID

	if w.Method == remove {
		return tx.Delete(ref)
	}
	patch := maps.Clone(w.Rows[0])
	patch["updated_at"] = now
	completion(patch, now)
	maps.Copy(row, patch)
	return tx.Update(ref, patch)
}

func insert(tx *docstore.Tx, owner, resource string, rows []doc) error {
	if resource == "action_items" {
		generation, err := taskGeneration(tx, owner)
		if err != nil {
			return err
		}
		for _, row := range rows {
			row["account_generation"] = generation
		}
	}
	for _, row := range rows {
		ref, e := rowRef(owner, resource, text(row["id"]))
		if e != nil {
			return e
		}
		if e = tx.Create(ref, row); e != nil {
			return e
		}
	}
	return nil
}
