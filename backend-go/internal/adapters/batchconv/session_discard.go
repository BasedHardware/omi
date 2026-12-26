package batchconv

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// DiscardEmpty removes only this session's untouched generated placeholder.
// A live row or a user edit survives an empty recognition result.
func (s SessionWriter) DiscardEmpty(ctx context.Context, a queue.Admitting, row session.Session) error {
	return s.discardEmpty(ctx, a, row, false)
}

func (s SessionWriter) discardEmpty(ctx context.Context, a queue.Admitting, row session.Session, provisional bool) error {
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != row.UID {
		return docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", row.ConversationID)
	if err != nil {
		return err
	}
	const path = "discard_empty"
	discard := func(tx *docstore.Tx) error {
		var fields map[string]any
		s.count(path, "read", 1)
		created, updated, err := tx.GetTimestamps(ref, &fields)
		found := !updated.IsZero()
		if err != nil {
			return err
		}
		if found && !provisional && merged(fields) && fields[sessionBinding] == row.ID {
			// Nothing to add to the row that absorbed this one.
			return survivorDeleted(tx, row)
		}
		if !found || truthy(fields["deleted"]) || fields[sessionBinding] != row.ID {
			if provisional {
				return nil
			}
			return lostSession(row, found, fields)
		}
		if err := s.retireDeviceBinding(tx, path, row); err != nil {
			return err
		}
		s.count(path, "write", 1)
		touched := provisional && !created.Equal(updated)
		if row.Live || touched || !untouchedPlaceholder(fields) {
			// A lost first write may have left its revision. The next session starts at the same one.
			return tx.Update(ref, map[string]any{sessionBinding: nil, "sync_batch_session_revision": nil})
		}
		return tx.Delete(ref)
	}
	return s.tx(ctx, a, path, discard)
}

// lostSession explains why a session's conversation no longer names it. Before the
// first flush, discardEmpty also leaves a cleared link, or no row where the session had
// its own. It never removes a recording the session matched: the owner did. A live
// recording that was let go can serve the next session by now, or be merged away.
func lostSession(row session.Session, found bool, fields map[string]any) error {
	deleted := truthy(fields["deleted"]) && (!row.Live || !merged(fields))
	unlinked := !deleted && (row.Live || fields[sessionBinding] == nil)
	if !found {
		unlinked = row.ConversationID == row.ID
	}
	if kind, _ := row.Kind.Normalize(); kind == session.ExternalUpload && row.Flushed == 0 && unlinked {
		return session.ErrUnlinked
	}
	return session.ErrDeleted
}

// untouchedPlaceholder recognizes a generated row without words or a user's edit.
// A row that has or had transcript parts is never one: its parts leave with a full delete.
func untouchedPlaceholder(row map[string]any) bool {
	return (openPlaceholder(row) || emptyV3Source(row)) && !userEdited(row) && !truthy(row[transcriptparts.PresentField])
}

// survivorDeleted reports ErrDeleted once the row that absorbed this one is deleted.
func survivorDeleted(tx *docstore.Tx, row session.Session) error {
	gone, err := tx.ConversationDeleted(row.UID, row.ConversationID)
	if err == nil && gone {
		return session.ErrDeleted
	}
	return err
}

// emptyV3Source recognizes a session's hidden v3 row that never got words.
func emptyV3Source(row map[string]any) bool {
	return row["recording"] == true && row["status"] == "completed" && !truthy(row["has_content"])
}

// ProvisionalCleanup retires a fenced session's device witness or named
// placeholder. Device cleanup must never touch the native conversation.
func (s SessionWriter) ProvisionalCleanup(q *queue.Store) func(context.Context, string, string, bool) error {
	return func(ctx context.Context, uid, id string, device bool) error {
		return q.Tenant(ctx, uid, func(scope *queue.Scope) error {
			if device {
				return s.tx(ctx, scope.Admitting(), "discard_empty", func(tx *docstore.Tx) error {
					return s.deleteDeviceBinding(tx, "discard_empty", uid, id)
				})
			}
			return s.discardEmpty(ctx, scope.Admitting(), session.Session{UID: uid, ID: id, ConversationID: id}, true)
		})
	}
}
