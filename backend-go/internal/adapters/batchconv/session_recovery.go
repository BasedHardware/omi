package batchconv

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	recoveryPath = "initialize_recover"
	mergedInto   = "sync_merged_into"
)

// A merged row is marked deleted, but its words moved to the row it names. Deleting that row
// tombstones this one, and callers check the tombstone first where they can name it.
func merged(fields map[string]any) bool { return value[string](fields, mergedInto) != "" }

func deviceMatch(row session.Session) bool {
	kind, _ := row.Kind.Normalize()
	return kind == session.ExternalUpload && !row.Metadata.UntrustedCapture &&
		row.Metadata.ConversationID == "" && row.Metadata.ClientDeviceID != ""
}

func deviceRef(uid, id string) (docstore.Ref, error) {
	return docstore.Doc("users", uid, "sync_device_bindings", id)
}

// Only a device match lacks an address in SQL before acknowledgement.
// Create its reverse lookup in the same transaction as the live binding.
func (s SessionWriter) bindDevice(tx *docstore.Tx, row session.Session, id string) error {
	if !deviceMatch(row) {
		return nil
	}
	ref, err := deviceRef(row.UID, row.ID)
	if err != nil {
		return err
	}
	s.count("initialize", "write", 1)
	return tx.Create(ref, map[string]any{"conversation_id": id})
}

func (s SessionWriter) deviceTarget(tx *docstore.Tx, row session.Session) (string, error) {
	ref, err := deviceRef(row.UID, row.ID)
	if err != nil {
		return "", err
	}
	var fields map[string]any
	found, err := s.read(tx, recoveryPath, ref, &fields)
	if err != nil || !found {
		return "", err
	}
	id := value[string](fields, "conversation_id")
	if id == "" {
		return "", session.ErrMissingBinding
	}
	return id, nil
}

// The first flush or empty discard runs after SQL has durably saved the
// target. Until then only a fenced purge may remove the witness.
func (s SessionWriter) retireDeviceBinding(tx *docstore.Tx, path string, row session.Session) error {
	kind, _ := row.Kind.Normalize()
	if kind != session.ExternalUpload || !row.Live || row.Metadata.ConversationID != "" || row.Flushed != 0 {
		return nil
	}
	return s.deleteDeviceBinding(tx, path, row.UID, row.ID)
}

func (s SessionWriter) deleteDeviceBinding(tx *docstore.Tx, path, uid, id string) error {
	ref, err := deviceRef(uid, id)
	if err != nil {
		return err
	}
	s.count(path, "write", 1)
	return tx.Delete(ref)
}

func (s SessionWriter) checkTombstone(tx *docstore.Tx, path, uid, id, purgeID string) error {
	ref, err := docstore.Doc("users", uid, "deleted_conversations", id)
	if err != nil {
		return err
	}
	s.count(path, "read", 1)
	found, err := tx.Get(ref, &struct{}{})
	if err == nil && found {
		return session.InitializationDeletionError{ID: purgeID}
	}
	return err
}

func (s SessionWriter) recoverDevice(tx *docstore.Tx, row session.Session, target *session.Conversation) error {
	if err := s.checkTombstone(tx, recoveryPath, row.UID, target.ID, row.ID); err != nil {
		return err
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", target.ID)
	if err != nil {
		return err
	}
	var fields map[string]any
	found, err := s.read(tx, recoveryPath, ref, &fields)
	if err != nil {
		return err
	}
	if fields["deleted"] == true && !merged(fields) {
		return session.InitializationDeletionError{ID: row.ID}
	}
	if !found || truthy(fields["deleted"]) || fields[sessionBinding] != row.ID {
		return session.ErrMissingBinding
	}
	target.Protection = value[string](fields, "data_protection_level")
	return nil
}

// Recover only accepts a witnessed binding. An absent one cannot distinguish
// a failed request from a committed write followed by a hard delete.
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
	err = s.publicationTx(ctx, a, row.Kind, recoveryPath, func(tx *docstore.Tx) error {
		if fenceErr := s.journal(tx, row, recoveryPath); fenceErr != nil {
			return fenceErr
		}
		var lookupErr error
		target, lookupErr = s.recoverTarget(tx, user, row)
		return lookupErr
	})
	return target, err
}

func (s SessionWriter) recoverTarget(tx *docstore.Tx, user docstore.Ref, row session.Session) (session.Conversation, error) {
	var target session.Conversation
	if kind, _ := row.Kind.Normalize(); kind == session.ExternalUpload {
		if err := s.checkTombstone(tx, recoveryPath, row.UID, row.ID, row.ID); err != nil {
			return target, err
		}
		if id := row.Metadata.ConversationID; id != "" && !row.Metadata.UntrustedCapture {
			if err := s.checkTombstone(tx, recoveryPath, row.UID, id, id); err != nil {
				return target, err
			}
		}
	}
	if deviceMatch(row) {
		id, err := s.deviceTarget(tx, row)
		if err != nil {
			return target, err
		}
		if id != "" {
			target = session.Conversation{ID: id, Live: true}
			err = s.recoverDevice(tx, row, &target)
			return target, err
		}
	}
	return s.boundConversation(tx, user, row)
}

func (s SessionWriter) boundConversation(tx *docstore.Tx, user docstore.Ref, row session.Session) (session.Conversation, error) {
	var target session.Conversation
	query := docstore.GroupScan{Collection: "conversations", Limit: 1, Fields: []string{"deleted", mergedInto, "data_protection_level"},
		Filters: []docstore.Filter{{Field: sessionBinding, Operator: "==", Value: row.ID}}}
	rows, queryErr := s.scan(tx, recoveryPath, user, query)
	if queryErr != nil {
		return target, queryErr
	}
	if len(rows) == 0 {
		if row.ConversationID != "" {
			return target, session.ErrDeleted
		}
		return target, session.ErrMissingBinding
	}
	id := relativeConversation(rows[0].Path)
	if rows[0].Fields["deleted"] == true && !merged(rows[0].Fields) {
		// Older device matches have no separate witness. The binding
		// query itself proves the deleted row belonged to this session.
		if deviceMatch(row) {
			return target, session.InitializationDeletionError{ID: row.ID}
		}
		return target, session.InitializationDeletionError{ID: id}
	}
	if truthy(rows[0].Fields["deleted"]) {
		return target, session.ErrMissingBinding
	}
	target = session.Conversation{ID: id, Live: id != row.ID, Protection: value[string](rows[0].Fields, "data_protection_level")}
	return target, nil
}
