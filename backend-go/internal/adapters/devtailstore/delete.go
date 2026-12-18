package devtailstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Keep only the operation identity. Replaying a DELETE needs no task content.
func (s *Store) deleteAction(ctx context.Context, c apix.Call, ref docstore.Ref, id string) (doc, error) {
	pending, err := rowRef(c.Tenant(), "dev_pending_cancellations", id)
	if err != nil {
		return nil, err
	}
	initial := c.Operation("cancel-" + id)
	var op string
	err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var row doc
		found, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		if !found {
			op, e = pendingCancellation(tx, pending)
			return e
		}
		if row["deleted"] == true {
			return devtail.Refuse(404, "Action item not found")
		}
		if row["is_locked"] == true {
			return devtail.Refuse(402, "A paid plan is required to access this action item.")
		}
		op = initial
		if e = tx.Create(pending, doc{"cleanup_pending": op}); e != nil {
			return e
		}
		return tx.Delete(ref)
	})
	if err != nil {
		return nil, err
	}
	if err = c.Err(); err != nil {
		return nil, err
	}
	cancelErr := s.Notifications.Sync(ctx, c, op, Reminder{ID: id, Deleted: true, Completed: true})
	if err = errors.Join(cancelErr, s.invalidate(ctx, c)); err != nil {
		return nil, err
	}
	return s.finishDelete(ctx, c, pending, op, false)
}

func (s *Store) finishDelete(ctx context.Context, c apix.Call, ref docstore.Ref, op string, keepTombstone bool) (doc, error) {
	err := s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var marker doc
		if _, e := tx.Get(ref, &marker); e != nil {
			return e
		}
		if marker["cleanup_pending"] != op {
			return nil
		}
		if keepTombstone {
			return tx.Update(ref, doc{"cleanup_pending": docstore.DeleteField})
		}
		return tx.Delete(ref)
	})
	if err != nil {
		return nil, err
	}
	return success(), nil
}

func pendingCancellation(tx *docstore.Tx, ref docstore.Ref) (string, error) {
	var marker doc
	if _, err := tx.Get(ref, &marker); err != nil {
		return "", err
	}
	op := text(marker["cleanup_pending"])
	if op == "" {
		return "", devtail.Refuse(404, "Action item not found")
	}
	return op, nil
}
