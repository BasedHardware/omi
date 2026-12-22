package batchconv

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	return s.tx(ctx, a, path, func(tx *docstore.Tx) error {
		var fields map[string]any
		s.count(path, "read", 1)
		created, updated, err := tx.GetTimestamps(ref, &fields)
		found := !updated.IsZero()
		if err != nil {
			return err
		}
		if !found || truthy(fields["deleted"]) || fields[sessionBinding] != row.ID {
			if provisional {
				return nil
			}
			return session.ErrDeleted
		}
		s.count(path, "write", 1)
		if row.Live || (provisional && !created.Equal(updated)) || truthy(fields["has_content"]) || truthy(fields["has_transcript_corrections"]) || fields["status"] != "processing" {
			return tx.Update(ref, map[string]any{sessionBinding: nil})
		}
		return tx.Delete(ref)
	})
}

// ProvisionalCleanup retires only the generated placeholder of a fenced session.
// Missing, deleted and detached documents need no further cleanup.
func (s SessionWriter) ProvisionalCleanup(q *queue.Store) func(context.Context, string, string) error {
	return func(ctx context.Context, uid, id string) error {
		return q.Tenant(ctx, uid, func(scope *queue.Scope) error {
			return s.discardEmpty(ctx, scope.Admitting(), session.Session{UID: uid, ID: id, ConversationID: id}, true)
		})
	}
}
