package chatsessionstore

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Delete unlinks attachments before cascading the owner's session and messages.
func (s *Store) Delete(ctx context.Context, call apix.Call, id string) (chatsessions.Status, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return chatsessions.Status{}, storageError(err)
	}
	ref, err := sessionRef(owner, id)
	if err != nil {
		return chatsessions.Status{}, sessionMissing()
	}
	scan := docstore.GroupScan{
		Collection: messages, Filters: []docstore.Filter{equal("chat_session_id", id)},
		Fields: []string{"id"}, Limit: 500,
	}
	providerAvailable := s.DeleteProviderFile != nil
	for {
		var pending []attachment
		done := false
		err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
			var batchErr error
			pending, done, batchErr = deleteSessionBatch(tx, owner, id, parent, ref, scan)
			return batchErr
		})
		if err != nil {
			return chatsessions.Status{}, storageError(err)
		}
		if len(pending) != 0 && providerAvailable {
			var cleanupErr error
			providerAvailable, cleanupErr = s.cleanupFiles(ctx, call, pending)
			if cleanupErr != nil {
				return chatsessions.Status{}, storageError(cleanupErr)
			}
		}
		if done {
			return chatsessions.Status{Status: "ok"}, nil
		}
	}
}

func deleteSessionBatch(tx *docstore.Tx, owner, sessionID string, parent, ref docstore.Ref, scan docstore.GroupScan) ([]attachment, bool, error) {
	var header map[string]any
	exists, err := tx.Get(ref, &header)
	if err != nil || !exists {
		return nil, !exists, err
	}
	if ids, ok := header["file_ids"].([]any); ok && len(ids) > 0 {
		held, holdErr := attachmentsHeld(tx, owner)
		if holdErr != nil {
			return nil, false, holdErr
		}
		if !held {
			pending, unlinkErr := unlinkAttachments(tx, owner, sessionID, parent, ref, ids)
			return pending, false, unlinkErr
		}
	}
	rows, err := tx.ScanChildren(parent, scan)
	if err != nil {
		return nil, false, err
	}
	if err := deleteRows(tx, owner, rows); err != nil {
		return nil, false, err
	}
	if len(rows) == scan.Limit {
		return nil, false, nil
	}
	return nil, true, tx.Delete(ref)
}

func deleteRows(tx *docstore.Tx, owner string, rows []docstore.ScanRow) error {
	for _, row := range rows {
		ref, err := docstore.Doc("users", owner, messages, rowID(row))
		if err != nil {
			return err
		}
		if err := tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}

// Clear removes messages and invalidates session context in fenced batches.
func (s *Store) Clear(ctx context.Context, call apix.Call, scope chatsessions.MessageScope) (chatsessions.Deleted, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return chatsessions.Deleted{}, storageError(err)
	}
	scan := docstore.GroupScan{
		Collection: messages, Filters: []docstore.Filter{messageFilter(scope)},
		Fields: []string{"id", "chat_session_id", "session_id", "text", "data_protection_level"}, Limit: 200,
	}
	result := chatsessions.Deleted{Status: chatsessions.Status{Status: "ok"}}
	for {
		var deleted int
		err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
			rows, err := tx.ScanChildren(parent, scan)
			if err != nil || len(rows) == 0 {
				deleted = 0
				return err
			}
			if err := s.clearBatch(tx, parent, owner, rows); err != nil {
				return err
			}
			deleted = len(rows)
			return nil
		})
		if err != nil {
			return chatsessions.Deleted{}, storageError(err)
		}
		result.Count += deleted
		if deleted < scan.Limit {
			return result, nil
		}
	}
}

type deletedMessages struct {
	rows     int64
	ids      map[string]bool
	previews map[string]bool
}

type sessionChange struct {
	ref    docstore.Ref
	fields map[string]any
}

func (s *Store) clearBatch(tx *docstore.Tx, parent docstore.Ref, owner string, rows []docstore.ScanRow) error {
	var user map[string]any
	_, err := tx.Get(parent, &user)
	if err != nil {
		return err
	}
	// Update uses Firestore's existence precondition, as in the Python batch.
	generation := integer(user["chat_context_generation"])
	changes, err := s.clearSessionChanges(tx, owner, rows)
	if err != nil {
		return err
	}
	if err := tx.Update(parent, map[string]any{"chat_context_generation": generation + 1}); err != nil {
		return err
	}
	if err := deleteRows(tx, owner, rows); err != nil {
		return err
	}
	for _, change := range changes {
		if err := tx.Update(change.ref, change.fields); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) clearSessionChanges(tx *docstore.Tx, owner string, rows []docstore.ScanRow) ([]sessionChange, error) {
	bySession := make(map[string]*deletedMessages)
	for _, row := range rows {
		id := textOr(row.Fields["chat_session_id"], textOr(row.Fields["session_id"], ""))
		if id == "" {
			continue
		}
		batch := bySession[id]
		if batch == nil {
			batch = &deletedMessages{ids: make(map[string]bool), previews: make(map[string]bool)}
			bySession[id] = batch
		}
		batch.rows++
		messageID := textOr(row.Fields["id"], rowID(row))
		batch.ids[messageID] = true
		text, textErr := s.messageText(owner, textOr(row.Fields["text"], ""), row.Fields["data_protection_level"])
		if textErr == nil && text != "" {
			batch.previews[preview(text)] = true
		}
	}
	changes := make([]sessionChange, 0, len(bySession))
	for id, batch := range bySession {
		ref, err := sessionRef(owner, id)
		if err != nil {
			return nil, err
		}
		var fields map[string]any
		exists, err := tx.Get(ref, &fields)
		if err != nil {
			return nil, err
		}
		if exists {
			changes = append(changes, sessionChange{ref: ref, fields: clearSessionFields(fields, s.sessionPreview(owner, fields), batch)})
		}
	}
	return changes, nil
}

func clearSessionFields(session map[string]any, line *string, batch *deletedMessages) map[string]any {
	revision := integer(session["shaped_context_revision"])
	fields := map[string]any{"shaped_context": docstore.DeleteField, "shaped_context_revision": revision + 1}
	if ids, ok := session["message_ids"].([]any); ok {
		fields["message_ids"] = slices.DeleteFunc(ids, func(id any) bool {
			text, ok := id.(string)
			return ok && batch.ids[text]
		})
	}
	if count, ok := session["message_count"].(int64); ok && count > 0 {
		fields["message_count"] = max(0, count-batch.rows)
	}
	if line != nil && batch.previews[*line] {
		fields["preview"] = nil
		if _, sealed := session[protectedPreview]; sealed {
			fields[protectedPreview] = docstore.DeleteField
		}
	}
	return fields
}

func preview(text string) string {
	chars := 0
	for at := range text {
		if chars == 100 {
			return text[:at]
		}
		chars++
	}
	return text
}
