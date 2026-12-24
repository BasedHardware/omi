package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// DeviceMatcher finds the live recording of a device upload before its first write.
type DeviceMatcher interface {
	MatchDevice(context.Context, queue.Admitting, session.Session) (string, error)
}

// deviceTarget keeps a saved match, so a later recording cannot replace one the
// owner deleted.
func deviceTarget(ctx context.Context, a queue.Admitting, row session.Session, writer session.ConversationWriter) (*string, error) {
	if !row.MatchesDevice() || (row.DeviceTarget != nil && *row.DeviceTarget != "") {
		return row.DeviceTarget, nil
	}
	matcher, ok := writer.(DeviceMatcher)
	if !ok {
		return nil, session.ErrInvalid
	}
	id, err := matcher.MatchDevice(ctx, a, row)
	return &id, err
}

// saveMatchSQL keeps the match on the session's first chunk, and for good that an
// earlier match was lost.
const saveMatchSQL = `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||jsonb_build_object('device_target',$3::text)
		||CASE WHEN $4 THEN jsonb_build_object('device_unsaved_since',received_at) ELSE '{}'::jsonb END
	WHERE uid=$1 AND chunk_key=(SELECT chunk_key FROM session_chunks WHERE uid=$1 AND session_id=$2
		ORDER BY received_at,chunk_key LIMIT 1)
	RETURNING (metadata->>'device_unsaved_since')::timestamptz`

// markInitialization saves the attempt with the recording it matched. A retry
// renews an attempt that can no longer land: Firestore ends a transaction after
// 270 seconds. It uses the same document ID and rereads every deletion.
func (s *Store) markInitialization(ctx context.Context, a queue.Admitting, row *session.Session, writer session.ConversationWriter, retry bool) (bool, error) {
	// A session closed as empty keeps live but loses the recording it was bound to.
	unsaved := row.Live && row.MatchesDevice() && row.DeviceTarget == nil
	target, err := deviceTarget(ctx, a, *row, writer)
	if err != nil {
		return false, err
	}
	row.DeviceTarget = target
	var marked bool
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if target != nil {
			var since *time.Time
			if saveErr := tx.QueryRow(ctx, saveMatchSQL, row.UID, row.ID, *target, unsaved).Scan(&since); saveErr != nil {
				return saveErr
			}
			row.DeviceUnsavedSince = stamp(since)
		}
		tag, markErr := tx.Exec(ctx, `UPDATE sessions SET initialize_started_at=clock_timestamp()
            WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL AND conversation_id IS NULL
              AND CASE WHEN $3 THEN initialize_started_at<=clock_timestamp()-interval '5 minutes' ELSE initialize_started_at IS NULL END`,
			row.UID, row.ID, retry)
		marked = tag.RowsAffected() == 1
		return markErr
	})
	return marked, err
}

// reopenEmptySQL reopens a session closed as empty. Closing removed any
// conversation its attempt made, so the next one is a first attempt. A live
// session was bound to a recording the owner may have deleted. It keeps its
// attempt, so an older worker, which does not check that, never creates for it.
const reopenEmptySQL = `empty_at=NULL,initialize_started_at=CASE WHEN sessions.empty_at IS NULL OR sessions.live THEN sessions.initialize_started_at END`

// ReopenHidden reopens uploads that an older worker closed as empty before their
// text landed. Nothing else would publish them.
func (s *Store) ReopenHidden(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `WITH hidden AS (
			SELECT uid,session_id FROM sessions
			WHERE dirty_since IS NOT NULL AND deleted_at IS NULL AND empty_at IS NOT NULL AND kind='external_upload'
			ORDER BY dirty_since LIMIT 32 FOR NO KEY UPDATE SKIP LOCKED
		) UPDATE sessions SET `+reopenEmptySQL+` FROM hidden h
		WHERE sessions.uid=h.uid AND sessions.session_id=h.session_id`)
	return err
}

// A device match can outlive the native purge. A witnessed target plus
// an explicit notice is conclusive even if the document is gone.
func deviceNotice(ctx context.Context, tx pgx.Tx, row session.Session, target session.Conversation, err error) error {
	if row.Kind != session.ExternalUpload || row.Metadata.ConversationID != "" || !target.Live ||
		target.ID == "" || (err != nil && !errors.Is(err, session.ErrMissingBinding)) {
		return err
	}
	var noticed bool
	if readErr := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_privacy_purges
		WHERE uid=$1 AND conversation_id=$2 AND NOT inferred)`, row.UID, target.ID).Scan(&noticed); readErr != nil {
		return readErr
	}
	if noticed {
		return session.InitializationDeletionError{ID: row.ID}
	}
	return err
}
