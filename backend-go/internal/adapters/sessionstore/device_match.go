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

// endLost settles a session whose conversation no longer names it. A lost commit of
// discardEmpty looks like a deletion, so an unlinked session goes back to recovery,
// which looks for the deletion's own records. It keeps its attempt, as in reopenEmptySQL.
func endLost(ctx context.Context, tx pgx.Tx, row session.Session, lost error) error {
	if !errors.Is(lost, session.ErrUnlinked) {
		return markSessionDeleted(ctx, tx, row.UID, row.ID)
	}
	_, err := tx.Exec(ctx, `UPDATE sessions SET conversation_id=NULL,conversation_version=NULL,
		initialize_started_at=COALESCE(initialize_started_at,clock_timestamp())
		WHERE uid=$1 AND session_id=$2`, row.UID, row.ID)
	return err
}

func markSessionDeleted(ctx context.Context, tx pgx.Tx, uid, id string) error {
	if _, err := tx.Exec(ctx, `UPDATE sessions SET deleted_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2`, uid, id); err != nil {
		return err
	}
	// Compute claims skip deleted sessions, so unclaimable pending chunks and
	// expired unauthorized reservations must settle here instead of blocking SealEpoch.
	// Active or authorized reservations stay open until their worker settles or expires.
	_, err := tx.Exec(ctx, `UPDATE session_chunks
		SET state='failed',lease_until=NULL,settled_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2
		  AND (state='pending' OR (state='reserved' AND authorized_at IS NULL AND lease_until<=statement_timestamp()))`,
		uid, id)
	return err
}
