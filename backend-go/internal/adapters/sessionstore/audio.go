package sessionstore

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	// AudioRetry is how long one save may take before the session is asked for
	// again. It frees the slot of a save that was lost or died.
	AudioRetry     = 15 * time.Minute
	audioRetryPage = 500

	// transcribed is a chunk whose speech its session may publish. A blocked phone retry settled after its
	// conversation stopped taking speech, so neither its words nor its audio belong there.
	transcribed = `c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)`
	// unsavedAudio is a published piece of s whose audio is not settled. A piece whose text was not in the
	// conversation, whose name holds other audio, or whose conversation has cloud sync off or lists no
	// saved audio, is looked at again whenever its session is saved.
	unsavedAudio = `c.uid=s.uid AND c.session_id=s.session_id AND ` + transcribed + ` AND COALESCE(c.result_revision,0)<=s.flushed
		AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))`
)

// AudioStates are the settled outcomes of one piece, and stay queryable on its
// row. Five mean speech without saved audio: staged_missing, no_retained_text,
// conflict, row_sync_off and unlisted_card. In the middle three the owner's data or settings refuse a copy.
func AudioStates() []string {
	return []string{
		"saved", "no_words", "staged_missing", "no_retained_text", "conflict",
		"row_sync_off", "unlisted_card", "gone", "sync_off", "unsupported_protection",
	}
}

// AudioTarget is a published revision whose playable audio Python still owes.
type AudioTarget struct {
	UID, ID   string
	Revision  int64
	Published time.Time
	// Retry distinguishes a repeated offer. The first offer has none.
	Retry time.Time
}

// AudioRequester asks for a published revision's playable audio.
type AudioRequester interface {
	OfferAudio(context.Context, queue.Admitting, AudioTarget)
}

// oweAudio records that the revision being published owes a save, and reports
// whether to ask for it now. While a save is out, later revisions wait for its
// answer, so a long recording is not saved once per publication. Switched off,
// the session stays owed.
func (s *Store) oweAudio(ctx context.Context, tx pgx.Tx, row session.Session, now time.Time) (bool, error) {
	if row.Kind != session.ExternalUpload {
		return false, nil
	}
	next := now
	if s.Audio != nil {
		next = now.Add(AudioRetry)
	}
	tag, err := tx.Exec(ctx, `UPDATE sessions s SET audio_retry_at=$3 WHERE s.uid=$1 AND s.session_id=$2
		AND (s.audio_retry_at IS NULL OR s.audio_retry_at<=$4) AND EXISTS (SELECT FROM session_chunks c WHERE `+unsavedAudio+`)`,
		row.UID, row.ID, next, now)
	return s.Audio != nil && tag.RowsAffected() == 1, err
}

// OverdueAudio claims the sessions whose save was never answered. It and
// OwedAudio read the whole sessions table, so call them about once a minute.
// Older workers cleared the slot on conflict. Claim those sessions too, after
// scheduled work. The save itself discovers when staging has expired.
func (s *Store) OverdueAudio(ctx context.Context, now time.Time) ([]AudioTarget, error) {
	rows, err := s.pool.Query(ctx, `WITH due AS (
			SELECT uid,session_id FROM sessions s WHERE deleted_at IS NULL AND (
				audio_retry_at<=$1 OR (audio_retry_at IS NULL AND kind='external_upload'
				AND conversation_id IS NOT NULL AND flushed>0 AND EXISTS (
					SELECT FROM session_chunks c WHERE c.audio_state='conflict' AND `+unsavedAudio+`)))
			ORDER BY audio_retry_at LIMIT $2 FOR NO KEY UPDATE SKIP LOCKED
		), claimed AS (
			UPDATE sessions s SET audio_retry_at=$1::timestamptz+$3::interval
			FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
			RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published
		)
		SELECT uid,session_id,flushed,published FROM claimed`, now, audioRetryPage, AudioRetry)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (AudioTarget, error) {
		target := AudioTarget{Retry: now}
		return target, r.Scan(&target.UID, &target.ID, &target.Revision, &target.Published)
	})
}

// OwedAudio counts the sessions that still owe a save.
func (s *Store) OwedAudio(ctx context.Context) (n int64, err error) {
	err = s.pool.QueryRow(ctx, "SELECT count(*) FROM sessions WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL").Scan(&n)
	return n, err
}

// UnsavedAudio returns a page of one session's published pieces without saved
// audio, in key order. A deleted, unpublished or record session is absent.
func (s *Store) UnsavedAudio(ctx context.Context, a queue.Admitting, id string, after session.IdempotencyKey, limit int) (session.Session, []session.Chunk, error) {
	if err := a.Err(); err != nil {
		return session.Session{}, nil, err
	}
	row, _, err := readSession(ctx, s.pool, a.Tenant(), id, false)
	if err != nil {
		return row, nil, err
	}
	if !row.DeletedAt.IsZero() || row.ConversationID == "" || row.Flushed == 0 || row.Kind != session.ExternalUpload {
		return row, nil, session.ErrAbsent
	}
	rows, err := s.pool.Query(ctx, "SELECT "+chunkColumns+` FROM sessions s JOIN session_chunks c ON `+unsavedAudio+`
		WHERE s.uid=$1 AND s.session_id=$2 AND c.chunk_key>$3 ORDER BY c.chunk_key LIMIT $4`, a.Tenant(), id, after, limit)
	if err != nil {
		return row, nil, err
	}
	chunks, err := pgx.CollectRows(rows, func(r pgx.CollectableRow) (session.Chunk, error) {
		var c session.Chunk
		return c, r.Scan(chunkFields(&c)...)
	})
	return row, chunks, err
}

// OwnsPieces reports whether every key names a transcribed piece of this one
// session. A piece settled while its owner had cloud sync off does not count, so
// nothing said then can turn sync on. An absent or deleted session owns none.
func (s *Store) OwnsPieces(ctx context.Context, a queue.Admitting, id string, keys []string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var owned bool
	err := s.pool.QueryRow(ctx, `SELECT NOT EXISTS (SELECT FROM unnest($3::text[]) AS asked(key) WHERE NOT EXISTS (
		SELECT FROM sessions s JOIN session_chunks c USING (uid,session_id)
		WHERE s.uid=$1 AND s.session_id=$2 AND s.deleted_at IS NULL AND c.chunk_key=asked.key
		AND c.audio_state IS DISTINCT FROM 'sync_off' AND `+transcribed+`))`,
		a.Tenant(), id, keys).Scan(&owned)
	return owned, err
}

// SettleAudio records what one save did with each piece. A finished save frees
// the session's slot; if pieces were published while it ran, the next save is
// asked for at once. An unfinished one stays owed and is retried.
func (s *Store) SettleAudio(ctx context.Context, a queue.Admitting, id string, pieces map[string][]string, finished bool, now time.Time) error {
	if err := a.Err(); err != nil {
		return err
	}
	for state := range pieces {
		if !slices.Contains(AudioStates(), state) {
			return session.ErrInvalid
		}
	}
	target := AudioTarget{UID: a.Tenant(), ID: id, Published: now, Retry: now}
	var more bool
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// The publication locks the session before its pieces too.
		err := tx.QueryRow(ctx, `SELECT flushed FROM sessions WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL FOR NO KEY UPDATE`,
			target.UID, id).Scan(&target.Revision)
		if errors.Is(err, pgx.ErrNoRows) {
			return session.ErrAbsent
		}
		if err != nil {
			return err
		}
		for state, keys := range pieces {
			if _, err = tx.Exec(ctx, `UPDATE session_chunks SET audio_state=$3 WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($4)
				AND state='complete' AND audio_state IS DISTINCT FROM $3 AND audio_state IS DISTINCT FROM 'saved'`, target.UID, id, state, keys); err != nil {
				return err
			}
		}
		if finished {
			more, err = s.freeAudio(ctx, tx, target, now)
		}
		return err
	})
	if err == nil && more && s.Audio != nil {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// freeAudio ends a session's save, or keeps the slot for the next one when it
// reports pieces that no save has settled.
func (s *Store) freeAudio(ctx context.Context, tx pgx.Tx, target AudioTarget, now time.Time) (more bool, err error) {
	var conflict bool
	err = tx.QueryRow(ctx, `SELECT count(*) FILTER (WHERE c.audio_state IS NULL)>0,
		count(*) FILTER (WHERE c.audio_state='conflict')>0 FROM sessions s JOIN session_chunks c ON `+unsavedAudio+`
		WHERE s.uid=$1 AND s.session_id=$2`, target.UID, target.ID).Scan(&more, &conflict)
	if err != nil {
		return false, err
	}
	var next *time.Time
	if conflict {
		next = nonzero(now.Add(AudioRetry)) // Never immediately offer the same conflict in a loop.
	}
	if more {
		next = &now
		if s.Audio != nil {
			next = nonzero(now.Add(AudioRetry))
		}
	}
	_, err = tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2", target.UID, target.ID, next)
	return more, err
}
