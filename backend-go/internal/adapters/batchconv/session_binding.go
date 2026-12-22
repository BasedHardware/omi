package batchconv

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func outsideNative(doc map[string]any, row session.Session) bool {
	kind, _ := row.Kind.Normalize()
	return kind == session.ExternalUpload && !rules.BatchTargetContains(doc, rules.AssignmentRow{
		"started_at": partTime(row.CaptureStart), "finished_at": partTime(row.CaptureEnd),
	})
}

func relativeConversation(path string) string {
	_, id, _ := strings.Cut(path, "/conversations/")
	return id
}

// Recover only rebinds a witnessed row after an ambiguous initialization. An
// absent row may have been deleted after a successful create, so it is final.
func (s SessionWriter) Recover(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if err := a.Err(); err != nil {
		return session.Conversation{}, err
	}
	if a.Tenant() != row.UID {
		return session.Conversation{}, docstore.ErrOwnerMismatch
	}
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return session.Conversation{}, err
	}
	var target session.Conversation
	err = s.tx(ctx, a, "initialize_recover", func(tx *docstore.Tx) error {
		if fenceErr := s.journal(tx, row, "initialize_recover"); fenceErr != nil {
			return fenceErr
		}
		query := docstore.GroupScan{Collection: "conversations", Limit: 2, Fields: []string{"deleted", "data_protection_level",
			"record_lane_owner", "record_audio_closed", "started_at", "finished_at", "sync_batch_session_revision", "is_locked"},
			Filters: []docstore.Filter{{Field: sessionBinding, Operator: "==", Value: row.ID}}}
		rows, queryErr := s.scan(tx, "initialize_recover", user, query)
		if queryErr != nil {
			return queryErr
		}
		if len(rows) > 1 {
			return session.ErrInvalid
		}
		if len(rows) == 0 || truthy(rows[0].Fields["deleted"]) {
			return session.ErrDeleted
		}
		id := relativeConversation(rows[0].Path)
		if row.Live && id != row.ID && id != row.ConversationID {
			return session.ErrInvalid
		}
		fields := rows[0].Fields
		if needsRebind(id, fields, row) {
			return s.moveBinding(tx, user, row, id, fields, &target)
		}
		target = session.Conversation{ID: id, Live: id != row.ID, Protection: value[string](fields, "data_protection_level")}
		return nil
	})
	return target, err
}

func needsRebind(id string, fields map[string]any, row session.Session) bool {
	return id != row.ID && row.Flushed == 0 && fields["sync_batch_session_revision"] == nil && outsideNative(fields, row)
}

// Move only a provisional binding. A lost commit response leaves exactly
// one witness for Recover, which can find the placeholder without recreating it.
func (s SessionWriter) moveBinding(tx *docstore.Tx, user docstore.Ref, row session.Session, id string, fields map[string]any, target *session.Conversation) error {
	ref, err := docstore.Doc("users", row.UID, "conversations", id)
	if err != nil {
		return err
	}
	if err = s.createSessionPlaceholder(tx, "initialize_recover", user, row, fields, target); err != nil {
		return err
	}
	s.count("initialize_recover", "write", 1)
	return tx.Update(ref, map[string]any{sessionBinding: nil})
}

// RebindCleanup is called only after the original recording's purge fenced
// the SQL session. A missing or detached placeholder is already retired.
func (s SessionWriter) RebindCleanup(q *queue.Store) func(context.Context, string, string) error {
	return func(ctx context.Context, uid, id string) error {
		return q.Tenant(ctx, uid, func(scope *queue.Scope) error {
			err := s.DiscardEmpty(ctx, scope.Admitting(), session.Session{UID: uid, ID: id, ConversationID: id})
			if errors.Is(err, session.ErrDeleted) {
				return nil
			}
			return err
		})
	}
}

func checkSessionWrite(row session.Session, stored map[string]any) (bool, error) {
	if truthy(stored["deleted"]) || value[string](stored, sessionBinding) != row.ID {
		return true, session.ErrDeleted
	}
	if value[int64](stored, "sync_batch_session_revision") >= row.Revision {
		return true, nil
	}
	// A recording can close while recognition runs. Check the whole
	// admitted interval inside the same transaction as the first write.
	if row.Live && needsRebind(row.ConversationID, stored, row) {
		return true, session.ErrRebind
	}
	return false, nil
}
