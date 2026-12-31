package chatsessionstore

import (
	"context"
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// An active hold lets the chat disappear but preserves all file records and text.
// Malformed authority must stop the operation before the session loses its links.
func attachmentsHeld(tx *docstore.Tx, owner string) (bool, error) {
	ref, err := docstore.Doc("legal_holds", owner)
	if err != nil {
		return false, err
	}
	var hold map[string]any
	exists, err := tx.Get(ref, &hold)
	if err != nil || !exists {
		return false, err
	}
	active, valid := hold["active"].(bool)
	if !valid || hold["schema_version"] != "legal_hold.v1" || hold["issuer"] != "admin" && hold["issuer"] != "legal_hold_service" {
		return false, internalFailure()
	}
	return active, nil
}

type attachment struct {
	ref docstore.Ref
	ids [2]string
}

func providerIDs(fields map[string]any) [2]string {
	ids := [2]string{textOr(fields["openai_file_id"], ""), ""}
	if video, ok := fields["video"].(map[string]any); ok {
		ids[1] = textOr(video["strip_file_id"], "")
	}
	return ids
}

// Commit the text removal and unlink together. Never query files with an empty
// ID list. Preserve any file still referenced by another chat session.
func unlinkAttachments(tx *docstore.Tx, owner, sessionID string, parent, session docstore.Ref, ids []any) ([]attachment, error) {
	n := min(len(ids), 30)
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{
		Collection: "files", Limit: 30, Fields: []string{"id", "openai_file_id", "document_text", "video"},
		Filters: []docstore.Filter{{Field: "id", Operator: "in", Value: ids[:n]}},
	})
	if err != nil {
		return nil, err
	}
	shared, err := sharedAttachmentIDs(tx, parent, sessionID, ids[:n])
	if err != nil {
		return nil, err
	}
	var pending []attachment
	for _, row := range rows {
		id := rowID(row)
		if id != row.Fields["id"] || shared[id] {
			continue
		}
		ref, refErr := docstore.Doc("users", owner, "files", id)
		if refErr != nil {
			return nil, refErr
		}
		file := attachment{ref: ref, ids: providerIDs(row.Fields)}
		if file.ids == [2]string{} {
			if err := tx.Delete(ref); err != nil {
				return nil, err
			}
			continue
		}
		if err := removeFileText(tx, ref, row.Fields); err != nil {
			return nil, err
		}
		pending = append(pending, file)
	}
	return pending, tx.Update(session, map[string]any{"file_ids": ids[n:]})
}

func sharedAttachmentIDs(tx *docstore.Tx, parent docstore.Ref, sessionID string, batch []any) (map[string]bool, error) {
	if len(batch) == 0 {
		return map[string]bool{}, nil
	}
	shared := make(map[string]bool)
	scan := docstore.GroupScan{
		Collection: "chat_sessions", Limit: 100, Fields: []string{"file_ids"},
		Filters: []docstore.Filter{{Field: "file_ids", Operator: "array-contains-any", Value: batch}},
	}
	for {
		sessions, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		collectSharedIDs(shared, sessions, sessionID)
		if len(sessions) < scan.Limit || allBatchShared(shared, batch) {
			return shared, nil
		}
		if scan, err = scan.AfterRow(sessions[len(sessions)-1]); err != nil {
			return nil, err
		}
	}
}

func collectSharedIDs(shared map[string]bool, sessions []docstore.ScanRow, sessionID string) {
	for _, s := range sessions {
		if rowID(s) == sessionID {
			continue
		}
		raw, ok := s.Fields["file_ids"].([]any)
		if !ok {
			continue
		}
		for _, v := range raw {
			if id, ok := v.(string); ok {
				shared[id] = true
			}
		}
	}
}

func allBatchShared(shared map[string]bool, batch []any) bool {
	for _, v := range batch {
		id, ok := v.(string)
		if ok && !shared[id] {
			return false
		}
	}
	return true
}

func removeFileText(tx *docstore.Tx, ref docstore.Ref, fields map[string]any) error {
	updates := make(map[string]any)
	if _, exists := fields["document_text"]; exists {
		updates["document_text"] = docstore.DeleteField
	}
	if video, ok := fields["video"].(map[string]any); ok && textOr(video["transcript"], "") != "" {
		updates["video.transcript"] = docstore.DeleteField
	}
	if len(updates) == 0 {
		return nil
	}
	return tx.Update(ref, updates)
}

// Never call the provider inside a retryable transaction. An unresolved file
// stays on its row so the account wipe can find and retry both provider IDs.
func (s *Store) cleanupFiles(ctx context.Context, call apix.Call, files []attachment) (bool, error) {
	available := true
	var removed []attachment
	for _, file := range files {
		var complete bool
		complete, available = s.deleteProviderIDs(ctx, file.ids)
		if complete {
			removed = append(removed, file)
		}
		if !available {
			break
		}
	}
	if len(removed) == 0 {
		return available, nil
	}
	return available, s.deleteCleanRows(ctx, call, removed)
}

func (s *Store) deleteProviderIDs(ctx context.Context, ids [2]string) (complete, available bool) {
	complete = true
	for _, id := range ids {
		if id == "" {
			continue
		}
		status := s.DeleteProviderFile(ctx, id)
		switch {
		case status == http.StatusNotFound || status >= 200 && status < 300:
		case status == http.StatusBadRequest || status == http.StatusForbidden:
			complete = false
		default:
			return false, false
		}
	}
	return complete, true
}

func (s *Store) deleteCleanRows(ctx context.Context, call apix.Call, removed []attachment) error {
	owner := call.Tenant()
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		held, err := attachmentsHeld(tx, owner)
		if err != nil || held {
			return err
		}
		var refs []docstore.Ref
		for _, file := range removed {
			var current map[string]any
			exists, readErr := tx.Get(file.ref, &current)
			if readErr != nil {
				return readErr
			}
			if exists && providerIDs(current) == file.ids {
				refs = append(refs, file.ref)
			}
		}
		for _, ref := range refs {
			if deleteErr := tx.Delete(ref); deleteErr != nil {
				return deleteErr
			}
		}
		return nil
	})
}
