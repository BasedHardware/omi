package sessionstore

import (
	"context"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// closeSession stops binding audio to a session whose conversation takes no more speech, and moves
// the refused chunks to the session that follows it. The caller holds the session row lock.
//
// The successor's ID depends only on the closed session, so a chunk that settles after the close
// joins the chunks moved before it. Locks go from a session to its successor, never back, and then to
// the chunks (README, "Lock order").
func closeSession(ctx context.Context, tx pgx.Tx, row session.Session, closed session.ClosedError) error {
	var next string
	var err error
	if len(closed.Keys) > 0 {
		if next, err = successor(ctx, tx, row); err != nil {
			return err
		}
	}
	if err = lockChunks(ctx, tx, row.UID, slices.Concat(closed.BlockedRetries, closed.Keys)); err != nil {
		return err
	}
	if err = blockRetries(ctx, tx, row, closed.BlockedRetries); err != nil {
		return err
	}
	if len(closed.Keys) > 0 {
		if err = moveChunks(ctx, tx, row.UID, row.ID, next, closed.Keys); err != nil {
			return err
		}
	}
	// Give up the moved range, or deleting this conversation would refuse the other one's audio.
	_, err = tx.Exec(ctx, `UPDATE sessions s SET closed_at=COALESCE(s.closed_at,clock_timestamp()),
		capture_start_s=COALESCE(kept.first,s.capture_start_s),capture_end_s=COALESCE(kept.last,s.capture_end_s),
		revision=CASE WHEN $4 THEN 0 ELSE s.revision END,
		flushed=CASE WHEN $4 THEN 0 WHEN $3 THEN s.flushed ELSE s.revision END,
		dirty_since=CASE WHEN $3 THEN s.dirty_since END
		FROM (SELECT min(capture_start_s) AS first,max(capture_end_s) AS last FROM session_chunks
			WHERE uid=$1 AND session_id=$2) kept
		WHERE s.uid=$1 AND s.session_id=$2`, row.UID, row.ID, closed.Rest, closed.Untouched)
	return err
}

// blockRetries keeps phone retries where they are. A late edit or share can close a card during vendor
// work. Never move the retry to a successor or acknowledge it as published.
func blockRetries(ctx context.Context, tx pgx.Tx, row session.Session, keys []session.IdempotencyKey) error {
	if len(keys) == 0 {
		return nil
	}
	tag, err := tx.Exec(ctx, `UPDATE session_chunks SET metadata=metadata||'{"phone_retry_blocked":true}'::jsonb
		WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($3) AND metadata ? 'phone_retry'`, row.UID, row.ID, keys)
	if err == nil && tag.RowsAffected() != int64(len(keys)) {
		err = session.ErrInvalid
	}
	return err
}

func successor(ctx context.Context, tx pgx.Tx, row session.Session) (string, error) {
	id := row.ID
	for range session.MaxSuccessors {
		id = session.SuccessorID(id)
		var usable bool
		// The no-op update takes the row lock.
		err := tx.QueryRow(ctx, `INSERT INTO sessions
			(uid,session_id,capture_start_s,capture_end_s,target_conversation_id,kind,journal_generation,last_chunk_at)
			SELECT uid,$3,capture_start_s,capture_end_s,target_conversation_id,kind,journal_generation,last_chunk_at
			FROM sessions WHERE uid=$1 AND session_id=$2
			ON CONFLICT (uid,session_id) DO UPDATE SET session_id=excluded.session_id
			RETURNING deleted_at IS NULL AND closed_at IS NULL AND empty_at IS NULL
				AND NOT EXISTS (SELECT FROM session_privacy_purges WHERE uid=$1 AND conversation_id=$3)`,
			row.UID, row.ID, id).Scan(&usable)
		if err != nil || usable {
			return id, err
		}
	}
	return "", session.ErrInvalid
}

func moveChunks(ctx context.Context, tx pgx.Tx, uid, from, to string, keys []session.IdempotencyKey) error {
	_, err := tx.Exec(ctx, `WITH advanced AS (
			UPDATE sessions SET revision=revision+1,dirty_since=COALESCE(dirty_since,clock_timestamp()),
				last_result_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$3 RETURNING revision
		)
		UPDATE session_chunks SET session_id=$3,audio_state=NULL,result_revision=(SELECT revision FROM advanced),
			backfill_revision=CASE WHEN backfill_revision>0 THEN (SELECT revision FROM advanced) ELSE backfill_revision END
		WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($4)`, uid, from, to, keys)
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `UPDATE sessions s SET capture_start_s=held.first,capture_end_s=held.last
		FROM (SELECT min(capture_start_s) AS first,max(capture_end_s) AS last FROM session_chunks
			WHERE uid=$1 AND session_id=$2) held
		WHERE s.uid=$1 AND s.session_id=$2 AND held.first IS NOT NULL`, uid, to)
	return err
}
