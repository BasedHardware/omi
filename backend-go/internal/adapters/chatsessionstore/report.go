package chatsessionstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Report invalidates the context of the physical row found by its logical message ID.
func (s *Store) Report(ctx context.Context, call apix.Call, id string) (chatsessions.ReportResponse, error) {
	owner := call.Tenant()
	parent, pathErr := docstore.Doc("users", owner)
	if pathErr != nil {
		return chatsessions.ReportResponse{}, storageError(pathErr)
	}
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		scan := docstore.GroupScan{Collection: messages, Filters: []docstore.Filter{equal("id", id)}, Fields: historyScan(chatsessions.MessageScope{}).Fields, Limit: 1}
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		if invalid := checkReport(rows); invalid != nil {
			return invalid
		}
		row := rows[0]
		ref, err := docstore.Doc("users", owner, messages, rowID(row))
		if err != nil {
			return err
		}
		var user map[string]any
		exists, err := tx.Get(parent, &user)
		if err != nil || !exists {
			return err
		}
		session := textOr(row.Fields["chat_session_id"], textOr(row.Fields["session_id"], ""))
		if session != "" {
			if err := invalidateSession(tx, owner, session); err != nil {
				return err
			}
		}
		if err := tx.Update(ref, map[string]any{"reported": true}); err != nil {
			return err
		}
		return tx.Update(parent, map[string]any{"chat_context_generation": integer(user["chat_context_generation"]) + 1})
	})
	return chatsessions.ReportResponse{Message: "Message reported"}, storageError(err)
}

func checkReport(rows []docstore.ScanRow) error {
	missing := &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Message not found"}
	if len(rows) == 0 {
		return missing
	}
	msg, err := storedMessage(rows[0].Fields)
	if err != nil {
		return missing
	}
	if msg["sender"] != "ai" {
		return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Only AI messages can be reported"}
	}
	if msg["reported"] == true {
		return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Message already reported"}
	}
	return nil
}

func invalidateSession(tx *docstore.Tx, owner, id string) error {
	ref, err := sessionRef(owner, id)
	if err != nil {
		return err
	}
	var session map[string]any
	exists, err := tx.Get(ref, &session)
	if err != nil || !exists {
		return err
	}
	return tx.Update(ref, map[string]any{"shaped_context": docstore.DeleteField, "shaped_context_revision": integer(session["shaped_context_revision"]) + 1})
}
