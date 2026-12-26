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

// AudioWait is why the save of a recording waits. The saver says so, and only these two let its staged
// copies be renewed. A save that is owed for any other reason, or because saving is off, has none.
type AudioWait string

const (
	// WaitUnplaced is an undated recording whose text is not placed yet, and may still be hidden.
	WaitUnplaced AudioWait = "unplaced"
	// WaitCardsUnread is a recording whose cards, which say what is hidden, could not be read.
	WaitCardsUnread AudioWait = "cards_unread"
)

// Valid reports whether w is one of the reasons.
func (w AudioWait) Valid() bool { return w == WaitUnplaced || w == WaitCardsUnread }

const (
	// The staging bucket removes a copy 14 days after it was written, and a renewal writes it anew. The last
	// renewal comes before day 31, so no copy is left 45 days after the sound arrived. What still waits then
	// needs a person. One on day 30 gives a copy that was renewed on day 22 those last days too.
	waitRenewAfter = 11 * 24 * time.Hour
	waitLastDay    = 30 * 24 * time.Hour
	waitRenewUntil = 31 * 24 * time.Hour
	waitRecent     = 2 * 24 * time.Hour
	waitCopyLife   = 14 * 24 * time.Hour

	// copyWritten is when the bucket wrote the staged copy: a generation is its time in microseconds.
	copyWritten = "to_timestamp(c.object_generation/1000000.0)"

	// waitingPiece is a staged piece of s that waits for its save and that nothing refuses to keep. A piece
	// another save has judged already is left out: it was hidden, or its owner had storage off.
	waitingPiece = `s.audio_wait IN ('unplaced','cards_unread') AND c.audio_wait IN ('unplaced','cards_unread')
		AND s.audio_retry_at IS NOT NULL AND s.kind='external_upload' AND ` + unsavedAudio + ` AND c.audio_state IS NULL
		AND c.staging_purge_if_refused_at IS NULL AND ` + visibleSession + `
		AND NOT EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=c.uid AND (o.deleting OR o.purge_staging))`

	// renewalDue takes now, waitRenewUntil, waitRenewAfter, waitLastDay and waitRecent as $1 to $5.
	renewalDue = `c.received_at>$1::timestamptz-$2::interval AND (` + copyWritten + `<=$1::timestamptz-$3::interval
		OR (c.received_at<=$1::timestamptz-$4::interval AND ` + copyWritten + `<=$1::timestamptz-$5::interval))`
)

// WaitingPiece is one staged copy that is due for renewal.
type WaitingPiece struct {
	UID, Conversation string
	Key               session.IdempotencyKey
	Generation        int64
}

// WaitingAudio returns the next page of copies due for renewal after the given one, oldest copy first. It reads
// the whole sessions table, so call it rarely.
func (s *Store) WaitingAudio(ctx context.Context, now time.Time, after WaitingPiece, limit int) ([]WaitingPiece, error) {
	rows, err := s.pool.Query(ctx, `SELECT c.uid,COALESCE(s.conversation_id,s.session_id),c.chunk_key,c.object_generation
		FROM sessions s JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id
		WHERE `+waitingPiece+` AND `+renewalDue+` AND (c.object_generation,c.uid,c.chunk_key)>($6,$7,$8)
		ORDER BY c.object_generation,c.uid,c.chunk_key LIMIT $9`,
		now, waitRenewUntil, waitRenewAfter, waitLastDay, waitRecent, after.Generation, after.UID, after.Key, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (WaitingPiece, error) {
		var p WaitingPiece
		return p, r.Scan(&p.UID, &p.Conversation, &p.Key, &p.Generation)
	})
}

// AudioWaits is what waits now, over all owners.
type AudioWaits struct {
	// Pieces wait for their save. Ended are those too old for another renewal whose copy the bucket still has.
	Pieces, Ended int
	// Renewed counts the copies renewed on this UTC day. A deleted recording takes its count with it.
	Renewed int
}

// AudioWaits counts them. It reads the whole sessions table, so call it rarely.
func (s *Store) AudioWaits(ctx context.Context, now time.Time) (w AudioWaits, err error) {
	err = s.pool.QueryRow(ctx, `SELECT count(*),count(*) FILTER (WHERE c.received_at<=$1::timestamptz-$2::interval AND `+copyWritten+`>$1::timestamptz-$3::interval),
			(SELECT COALESCE(sum(audio_renewed),0) FROM sessions WHERE audio_renewed_on=($1::timestamptz AT TIME ZONE 'UTC')::date)
		FROM sessions s JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id WHERE `+waitingPiece,
		now, waitRenewUntil, waitCopyLife).Scan(&w.Pieces, &w.Ended, &w.Renewed)
	return w, err
}

// RenewWaiting reads the piece again, lets renew copy its object and records the new copy. False means that the
// piece is no longer due. The caller holds the owner's shared privacy lock from before this read until after the
// record, so an erasure comes wholly before or wholly after it, and removes every version of the name.
//
// A crash between the copy and the record leaves a row that names the copy before. The object says which one it
// replaced, so readers still find it and the next pass records it.
func (s *Store) RenewWaiting(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, now time.Time,
	renew func(queue.Admitting, session.ObjectRef) (session.ObjectRef, error),
) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var old session.ObjectRef
	var id string
	err := s.pool.QueryRow(ctx, `SELECT c.object_uri,c.object_generation,c.session_id
		FROM sessions s JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id
		WHERE c.uid=$6 AND c.chunk_key=$7 AND `+waitingPiece+` AND `+renewalDue,
		now, waitRenewUntil, waitRenewAfter, waitLastDay, waitRecent, a.Tenant(), key).Scan(&old.URI, &old.Generation, &id)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	fresh, err := renew(a, old)
	if err != nil {
		return false, err
	}
	ctx, cancel := pg.Cleanup(ctx, 5*time.Second) // The bucket has changed already.
	defer cancel()
	uid := a.Tenant()
	return true, pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// The session before its piece, like every other writer.
		if _, err := tx.Exec(ctx, `UPDATE sessions SET audio_renewed_on=today,
				audio_renewed=1+CASE WHEN audio_renewed_on=today THEN COALESCE(audio_renewed,0) ELSE 0 END
			FROM (SELECT ($3::timestamptz AT TIME ZONE 'UTC')::date AS today) d WHERE uid=$1 AND session_id=$2`,
			uid, id, now); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `UPDATE session_chunks SET object_generation=$4
			WHERE uid=$1 AND chunk_key=$2 AND object_generation=$3`, uid, key, old.Generation, fresh.Generation)
		return err
	})
}

// waitAudio stores why the session waits, on it and on the pieces it waits for.
func waitAudio(ctx context.Context, tx pgx.Tx, uid, id string, wait AudioWait) error {
	if _, err := tx.Exec(ctx, "UPDATE sessions SET audio_wait=$3 WHERE uid=$1 AND session_id=$2", uid, id, wait); err != nil {
		return err
	}
	_, err := tx.Exec(ctx, `UPDATE session_chunks c SET audio_wait=$3 FROM sessions s WHERE s.uid=$1 AND s.session_id=$2 AND `+unsavedAudio+`
		AND c.audio_state IS NULL AND c.audio_wait IS DISTINCT FROM $3`, uid, id, wait)
	return err
}
