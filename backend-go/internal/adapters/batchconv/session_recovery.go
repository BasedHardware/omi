package batchconv

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	recoveryPath = "initialize_recover"
	mergedInto   = "sync_merged_into"
)

func deviceRef(uid, id string) (docstore.Ref, error) {
	return docstore.Doc("users", uid, "sync_device_bindings", id)
}

// Only a device match lacks an address in SQL before acknowledgement.
// Create its reverse lookup in the same transaction as the live binding.
func (s SessionWriter) bindDevice(tx *docstore.Tx, row session.Session, id string) error {
	if !row.MatchesDevice() {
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
	var marker struct {
		Source bool `firestore:"v3_source_notice"`
	}
	found, err := tx.Get(ref, &marker)
	if err == nil && found {
		// Only the source notice can account for shared originals. Retry
		// initialization until its scoped fence exists instead of opening
		// an owner-wide, rangeless conversation purge.
		if marker.Source {
			return session.ErrMissingBinding
		}
		return session.InitializationDeletionError{ID: purgeID}
	}
	return err
}

// A deleted row carrying this session's own binding was already handled
// by legacy callers. Only a scoped notice or a failed read changes that decision.
func (s SessionWriter) checkBoundSource(tx *docstore.Tx, path string, row session.Session, id string) error {
	err := s.checkTombstone(tx, path, row.UID, id, row.ID)
	if errors.Is(err, session.ErrDeleted) {
		return nil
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
	// The next flush follows a merged row. Deleting the row it names tombstones this one.
	if !found || (truthy(fields["deleted"]) && !merged(fields)) || fields[sessionBinding] != row.ID {
		return session.ErrMissingBinding
	}
	target.Protection = value[string](fields, "data_protection_level")
	return nil
}

// Python commits this notice with every hard delete of a session's conversation
// (database/go_conversation_purge.py) and removes it only after SQL has the purge.
func deletionNotice(uid, id string) (docstore.Ref, error) {
	key := sha256.Sum256([]byte("go-conversation-notice\x00" + uid + "\x00" + id))
	return docstore.Doc("conversation_batch_purge_jobs", hex.EncodeToString(key[:]))
}

// checkNeverDeleted runs in the transaction that creates the conversation, so no
// deletion can slip in between. The caller holds the privacy lock that a
// delivered notice needs. An undelivered one refuses until SQL has the purge.
func (s SessionWriter) checkNeverDeleted(tx *docstore.Tx, path string, row session.Session) error {
	if kind, _ := row.Kind.Normalize(); kind != session.ExternalUpload {
		return nil
	}
	if err := s.checkTombstone(tx, path, row.UID, row.ID, row.ID); err != nil {
		return err
	}
	ref, err := deletionNotice(row.UID, row.ID)
	if err != nil {
		return err
	}
	s.count(path, "read", 1)
	found, err := tx.Get(ref, &struct{}{})
	if err == nil && found {
		return session.ErrInitializeRefused
	}
	if err != nil || row.DeviceUnsavedSince.IsZero() {
		return err
	}
	return s.checkLostMatch(tx, path, row)
}

// lostMatchAge stays inside the 30 days tombstones are kept.
const lostMatchAge = 25 * 24 * time.Hour

// checkLostMatch covers a session closed as empty before matches were saved, which
// lost the recording it was bound to. Any conversation the owner deleted since its
// audio arrived could be that recording, so the words wait. The margin covers clocks that disagree.
func (s SessionWriter) checkLostMatch(tx *docstore.Tx, path string, row session.Session) error {
	waiting := errors.Join(session.ErrMissingBinding, session.ErrInitializeRefused)
	if s.Clock.Now().Sub(row.DeviceUnsavedSince) > lostMatchAge {
		return waiting
	}
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return err
	}
	deleted, err := s.scan(tx, path, user, docstore.GroupScan{Collection: "deleted_conversations", Limit: 1, Fields: []string{"deleted_at"},
		Filters: []docstore.Filter{{Field: "deleted_at", Operator: ">=", Value: row.DeviceUnsavedSince.Add(-5 * time.Minute)}},
		Orders:  []docstore.ScanOrder{{Field: "deleted_at"}}})
	if err == nil && len(deleted) > 0 {
		return waiting
	}
	return err
}

// MatchDevice finds the live recording a device upload belongs to. The caller
// saves it before Initialize, so a retry still knows it after a deletion.
func (s SessionWriter) MatchDevice(ctx context.Context, a queue.Admitting, row session.Session) (string, error) {
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return "", err
	}
	var id string
	err = s.tx(ctx, a, "initialize", func(tx *docstore.Tx) error {
		live, fields, scanErr := s.scanDevice(tx, user, row)
		if id = live; live != "" && outsideNative(fields, row) {
			id = ""
		}
		return scanErr
	})
	return id, err
}

// deviceSessionLive reads the saved match by its ID. A deleted recording takes
// the upload with it instead of leaving it to become its own conversation.
func (s SessionWriter) deviceSessionLive(tx *docstore.Tx, row session.Session) (string, map[string]any, error) {
	live, fields, err := s.namedSessionLive(tx, row, *row.DeviceTarget)
	if errors.Is(err, session.ErrDeleted) {
		return "", nil, session.InitializationDeletionError{ID: row.ID}
	}
	if fields["recording"] != true {
		live = ""
	}
	return live, fields, err
}

// Recover accepts only a witnessed binding. ErrInitializeAbsent means there is
// none; Initialize decides whether one may still be created.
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
	err = s.tx(ctx, a, recoveryPath, func(tx *docstore.Tx) error {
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
	if row.MatchesDevice() {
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

func relativeConversation(path string) string {
	_, id, _ := strings.Cut(path, "/conversations/")
	return id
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
		if kind, _ := row.Kind.Normalize(); kind != session.ExternalUpload {
			return target, session.ErrMissingBinding
		}
		return target, session.ErrInitializeAbsent
	}
	id := relativeConversation(rows[0].Path)
	if rows[0].Fields["deleted"] == true && !merged(rows[0].Fields) {
		if row.MatchesDevice() {
			// An old binding can be the only witness. Keep its source ID
			// for the SQL notice check before retiring the device session.
			if err := s.checkBoundSource(tx, recoveryPath, row, id); err != nil {
				return session.Conversation{ID: id, Live: true}, err
			}
			return target, session.InitializationDeletionError{ID: row.ID}
		}
		return target, session.InitializationDeletionError{ID: id}
	}
	if truthy(rows[0].Fields["deleted"]) && !merged(rows[0].Fields) {
		return target, session.ErrMissingBinding
	}
	target = session.Conversation{ID: id, Live: id != row.ID, Protection: value[string](rows[0].Fields, "data_protection_level")}
	return target, nil
}

func (s SessionWriter) bindLive(tx *docstore.Tx, path string, row session.Session, live string) error {
	if row.MatchesDevice() && (row.DeviceTarget == nil || *row.DeviceTarget != live) {
		// This recording started after the match was saved. Save it first.
		return session.ErrInitializeRefused
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", live)
	if err != nil {
		return err
	}
	if err = s.bindDevice(tx, row, live); err != nil {
		return err
	}
	s.count(path, "write", 1)
	return tx.Update(ref, map[string]any{sessionBinding: row.ID})
}
