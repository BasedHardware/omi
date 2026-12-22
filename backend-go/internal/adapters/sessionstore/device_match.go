package sessionstore

import (
	"context"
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

// markInitialization saves the attempt with the recording it matched.
func (s *Store) markInitialization(ctx context.Context, a queue.Admitting, row *session.Session, writer session.ConversationWriter) (bool, error) {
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
            WHERE uid=$1 AND session_id=$2 AND initialize_started_at IS NULL AND deleted_at IS NULL`, row.UID, row.ID)
		marked = tag.RowsAffected() == 1
		return markErr
	})
	return marked, err
}

// reopenEmptySQL reopens a session closed as empty. Closing removed any
// conversation its attempt made, so the next one is a first attempt.
const reopenEmptySQL = `empty_at=NULL,initialize_started_at=CASE WHEN sessions.empty_at IS NULL THEN sessions.initialize_started_at END`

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
