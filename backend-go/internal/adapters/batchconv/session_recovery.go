package batchconv

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"slices"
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
	if err := s.checkNotice(tx, path, row.UID, row.ID); err != nil || row.DeviceUnsavedSince.IsZero() {
		return err
	}
	return s.checkLostMatch(tx, path, row, row.DeviceUnsavedSince, false)
}

func (s SessionWriter) checkNotice(tx *docstore.Tx, path, uid, id string) error {
	ref, err := deletionNotice(uid, id)
	if err != nil {
		return err
	}
	s.count(path, "read", 1)
	found, err := tx.Get(ref, &struct{}{})
	if err == nil && found {
		return session.ErrInitializeRefused
	}
	return err
}

// checkMissingTarget covers a named conversation that is gone without a tombstone.
// A manual merge removes its sources that way, and only the tombstone of the merged
// conversation shows that the owner deleted them later. It does not name them.
func (s SessionWriter) checkMissingTarget(tx *docstore.Tx, row session.Session, id string) error {
	if err := s.checkNotice(tx, "initialize", row.UID, id); err != nil {
		return err
	}
	return s.checkLostMatch(tx, "initialize", row, partTime(row.CaptureStart), true)
}

// phoneClockLead is how far ahead of the server's clock admission lets a capture time be.
const phoneClockLead = 10 * time.Minute

const (
	// Stay inside the 30 days tombstones are kept.
	lostMatchAge = 25 * 24 * time.Hour
	// Cover histories of 800 with room while bounding reads and locks per attempt.
	lostMatchLimit = 2000
	lostMatchPage  = 300
	// Older tombstones only saved creation time. The largest observed
	// delay from start to creation was 27m30s (SCA-10718).
	legacyCreationMargin = time.Hour
)

// checkLostMatch covers a session closed as empty before matches were saved.
// Its original recording must have passed scanDevice's inclusive start bound.
func (s SessionWriter) checkLostMatch(tx *docstore.Tx, path string, row session.Session, since time.Time, named bool) error {
	waiting := errors.Join(session.ErrMissingBinding, session.ErrInitializeRefused)
	if s.Clock.Now().Sub(since) > lostMatchAge {
		return waiting
	}
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return err
	}
	// A deleted_at filter would silently drop undated markers. Page by
	// document name in the same transaction that creates the placeholder.
	query := docstore.GroupScan{
		Collection: "deleted_conversations",
		Fields:     []string{"deleted_at", "created_at", "started_at", "has_merged_sources"},
	}
	since = since.Add(-5 * time.Minute) // allow for clock skew
	if named {
		since = since.Add(-phoneClockLead) // the phone named this time, not the server
	}
	end := partTime(row.CaptureEnd)
	for remaining := lostMatchLimit; ; {
		// One extra row on the final page distinguishes exactly full from overflow.
		query.Limit = min(lostMatchPage, remaining+1)
		read := 0
		var legacy []string
		err := tx.ScanChildrenEach(user, query, func(marker docstore.ScanRow) (bool, error) {
			read++
			query.AfterPath = marker.Path
			id, safe := lostMatchMarker(marker, row.UID, since, end, named)
			if read > remaining || !safe {
				return true, waiting
			}
			if id != "" {
				legacy = append(legacy, id)
			}
			return false, nil
		})
		s.count(path, "read", max(1, read))
		if err != nil {
			return err // A failed read also creates nothing, and the transaction retries contention.
		}
		if err := s.checkLegacyDonors(tx, path, user, legacy); err != nil {
			return err
		}
		if read < query.Limit {
			return nil
		}
		remaining -= read
	}
}

// lostMatchMarker returns a legacy survivor to check, if any, and whether
// the marker itself rules out a match.
func lostMatchMarker(marker docstore.ScanRow, uid string, since, end time.Time, named bool) (legacy string, safe bool) {
	at := value[time.Time](marker.Fields, "deleted_at")
	if at.IsZero() {
		return "", false
	}
	if at.Before(since) {
		return "", true
	}
	_, exact := marker.Fields["started_at"]
	if named && exact && !truthy(marker.Fields["has_merged_sources"]) {
		return "", true // Another conversation's own deletion. The named one has no tombstone.
	}
	if !startsAfterUpload(marker.Fields, end) {
		return "", false
	}
	if exact {
		return "", true
	}
	id, ok := strings.CutPrefix(marker.Path, "users/"+uid+"/deleted_conversations/")
	return id, ok && id != ""
}

// A legacy survivor has no merge flag. Until delete_conversation_with_sync_sources
// tombstones each donor and removes it, its redirect is still in conversations.
// Check both sides in the same snapshot, even if the survivor is already gone.
func (s SessionWriter) checkLegacyDonors(tx *docstore.Tx, path string, user docstore.Ref, ids []string) error {
	for group := range slices.Chunk(ids, 30) { // Firestore IN limit
		donors, err := s.scan(tx, path, user, docstore.GroupScan{
			Collection: "conversations", Limit: 1, Fields: []string{mergedInto},
			Filters: []docstore.Filter{{Field: mergedInto, Operator: "in", Value: group}},
		})
		if err != nil {
			return err
		}
		if len(donors) != 0 {
			return errors.Join(session.ErrMissingBinding, session.ErrInitializeRefused)
		}
	}
	return nil
}

func startsAfterUpload(marker map[string]any, end time.Time) bool {
	// The survivor's own start cannot exclude an earlier donor. Its
	// deletion can be accepted before the donor tombstones are written.
	created := value[time.Time](marker, "created_at")
	if created.IsZero() || truthy(marker["has_merged_sources"]) {
		return false
	}
	if _, present := marker["started_at"]; present {
		// A null or malformed start is unknown, not a legacy marker. The first
		// server audio can move a live start past an upload that belonged to
		// the recording. Creation keeps the earlier bound.
		return created.After(end) && value[time.Time](marker, "started_at").After(end)
	}
	return created.After(end.Add(legacyCreationMargin))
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
		if row.Metadata.JournalGeneration != nil {
			return session.ErrInvalid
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
		// An empty cleanup removed the witness. The saved match still names the recording.
		if row.DeviceTarget != nil && *row.DeviceTarget != "" {
			if err := s.checkTombstone(tx, recoveryPath, row.UID, *row.DeviceTarget, row.ID); err != nil {
				return target, err
			}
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
		if kind, _ := row.Kind.Normalize(); kind != session.ExternalUpload {
			return target, session.ErrMissingBinding
		}
		return s.reclaimOwn(tx, user, row)
	}
	id := relativeConversation(rows[0].Path)
	if rows[0].Fields["deleted"] == true && !merged(rows[0].Fields) {
		// Older device matches have no separate witness. The binding
		// query itself proves the deleted row belonged to this session.
		if row.MatchesDevice() {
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

// reclaimOwn links a session again to the conversation it created. Closing a session
// as empty keeps a conversation that was changed or quarantined and only clears its
// link, so words that arrive later would otherwise collide with it on every create.
func (s SessionWriter) reclaimOwn(tx *docstore.Tx, user docstore.Ref, row session.Session) (session.Conversation, error) {
	ref, err := docstore.Doc("users", row.UID, "conversations", row.ID)
	if err != nil {
		return session.Conversation{}, err
	}
	var fields map[string]any
	found, err := s.read(tx, recoveryPath, ref, &fields)
	if err != nil {
		return session.Conversation{}, err
	}
	link, cleared := fields[sessionBinding]
	if !found || !cleared || link != nil || truthy(fields["deleted"]) {
		return session.Conversation{}, session.ErrInitializeAbsent
	}
	if err = s.checkNeverDeleted(tx, recoveryPath, row); err != nil {
		return session.Conversation{}, err
	}
	if _, _, err = s.ownerPolicy(tx, recoveryPath, user, fields); err != nil {
		return session.Conversation{}, err
	}
	s.count(recoveryPath, "write", 1)
	return session.Conversation{ID: row.ID, Protection: value[string](fields, "data_protection_level")},
		tx.Update(ref, map[string]any{sessionBinding: row.ID})
}

// ownerPolicy reads the owner's settings and refuses new words they no longer allow. Cloud sync off
// refuses new uploads at intake. Words of audio accepted before it are still published.
func (s SessionWriter) ownerPolicy(tx *docstore.Tx, path string, user docstore.Ref, original map[string]any) (map[string]any, string, error) {
	var policy map[string]any
	found, err := s.read(tx, path, user, &policy)
	if err != nil {
		return nil, "", err
	}
	if !found {
		return nil, "", session.ErrInitializeRefused
	}
	level := value[string](policy, "data_protection_level")
	if level == "" {
		level = "enhanced"
	}
	if (original["data_protection_level"] == "enhanced" && level != "enhanced") || (level != "standard" && level != "enhanced") || policy["migration_status"] != nil {
		return nil, "", errors.Join(ErrPrivacy, session.ErrInitializeRefused)
	}
	return policy, level, nil
}

func (s SessionWriter) bindLive(tx *docstore.Tx, path string, row session.Session, live string, stored map[string]any) error {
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
	fields := map[string]any{sessionBinding: row.ID}
	if stored[sessionRevision] != nil {
		// A native publication leaves a revision without a session ID. The newly bound upload
		// starts its own sequence, and zero still says the row was published (takesNoSpeech).
		fields[sessionRevision] = int64(0)
	}
	return tx.Update(ref, fields)
}
