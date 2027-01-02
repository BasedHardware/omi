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
	// saved audio, is looked at again whenever its session is saved. A piece due for erasure or erased
	// is not saved, and switching storage on again does not take that back.
	unsavedAudio   = `c.uid=s.uid AND c.session_id=s.session_id AND ` + stagedAudio + ` AND COALESCE(c.result_revision,0)<=s.flushed`
	stagedAudio    = transcribed + ` AND c.staging_purge_at IS NULL AND c.object_uri IS NOT NULL AND ` + unsettledAudio
	unsettledAudio = `(c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))`
)

// storesAudio leaves out a session of an owner who has storage off, has end-to-end encryption or is deleting
// the account. It stays owed, and is saved once the owner stores audio again and the copy has not expired.
const storesAudio = `NOT EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=s.uid AND (o.refused OR o.deleting OR o.purge_staging))`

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
// or left to the saver, the session stays owed.
func (s *Store) oweAudio(ctx context.Context, tx pgx.Tx, row session.Session, now time.Time) (bool, error) {
	if row.Kind != session.ExternalUpload {
		return false, nil
	}
	next, offer := now, s.offersAudio()
	if offer {
		next = now.Add(AudioRetry)
	}
	tag, err := tx.Exec(ctx, `UPDATE sessions s SET audio_retry_at=$3 WHERE s.uid=$1 AND s.session_id=$2
		AND (s.audio_retry_at IS NULL OR s.audio_retry_at<=$4) AND EXISTS (SELECT FROM session_chunks c WHERE `+unsavedAudio+`)`,
		row.UID, row.ID, next, now)
	return offer && tag.RowsAffected() == 1, err
}

// offersAudio reports whether to ask Python for a save as soon as it is owed.
func (s *Store) offersAudio() bool { return s.Audio != nil && !s.AudioPull }

// OverdueAudio retries unanswered push requests in lease order.
func (s *Store) OverdueAudio(ctx context.Context, now time.Time) ([]AudioTarget, error) {
	return leaseAudio(ctx, s.pool, now, audioRetryPage, `WITH due AS (
		SELECT uid,session_id,audio_retry_at AS priority FROM sessions s
		WHERE audio_retry_at<=$1 AND COALESCE(last_result_at,last_chunk_at)>=$4 AND deleted_at IS NULL AND `+storesAudio+`
		ORDER BY priority LIMIT $2 FOR NO KEY UPDATE SKIP LOCKED
	)`+leaseAudioSQL, time.Time{})
}

const leaseAudioSQL = `, claimed AS (
		UPDATE sessions s SET audio_retry_at=$1::timestamptz+$3::interval
		FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
		RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published,due.priority
	)
	SELECT uid,session_id,flushed,published FROM claimed ORDER BY priority`

func leaseAudio(ctx context.Context, db interface {
	Query(context.Context, string, ...any) (pgx.Rows, error)
}, now time.Time, limit int, query string, args ...any) ([]AudioTarget, error) {
	if limit == 0 {
		return nil, nil
	}
	rows, err := db.Query(ctx, query, append([]any{now, limit, AudioRetry}, args...)...)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (AudioTarget, error) {
		target := AudioTarget{Retry: now}
		return target, r.Scan(&target.UID, &target.ID, &target.Revision, &target.Published)
	})
}

// OwedAudio measures the age of the oldest owed publication in the same scan
// as the count. Use the same publication clock as OverdueAudio, never the lease.
// Audio that waits for its owner to turn storage on again is not overdue.
func (s *Store) OwedAudio(ctx context.Context) (n int64, oldestSeconds float64, err error) {
	err = s.pool.QueryRow(ctx, `SELECT count(*),
		GREATEST(0,EXTRACT(EPOCH FROM now()-min(COALESCE(last_result_at,last_chunk_at))))::float8
		FROM sessions s WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL AND `+storesAudio).Scan(&n, &oldestSeconds)
	return n, oldestSeconds, err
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
// session. A piece settled while its owner had cloud sync off, or due for erasure or erased because
// of it, does not count, so nothing said then can turn sync on. An absent or deleted session owns none.
func (s *Store) OwnsPieces(ctx context.Context, a queue.Admitting, id string, keys []string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var owned bool
	err := s.pool.QueryRow(ctx, `SELECT NOT EXISTS (SELECT FROM unnest($3::text[]) AS asked(key) WHERE NOT EXISTS (
		SELECT FROM sessions s JOIN session_chunks c USING (uid,session_id)
		WHERE s.uid=$1 AND s.session_id=$2 AND s.deleted_at IS NULL AND c.chunk_key=asked.key
		AND c.audio_state IS DISTINCT FROM 'sync_off' AND ((c.staging_purge_at IS NULL AND c.object_uri IS NOT NULL) OR c.audio_state='saved') AND `+transcribed+`))`,
		a.Tenant(), id, keys).Scan(&owned)
	return owned, err
}

// SettleAudio records what one save did with each piece. A finished save frees
// the session's slot; if pieces were published while it ran, the next save is
// asked for at once. An unfinished one stays owed and is retried. So does one that found its owner's
// storage off, until the staged copies expire: the owner may turn it on again.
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
	var offer, cleared bool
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
			if _, err = tx.Exec(ctx, `UPDATE session_chunks c SET audio_state=$3 WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($4)
				AND state='complete' AND audio_state IS DISTINCT FROM $3 AND audio_state IS DISTINCT FROM 'saved'
				AND NOT ($3='sync_off' AND `+copyKept+`)`, target.UID, id, state, keys); err != nil {
				return err
			}
		}
		if finished {
			offer, cleared, err = s.freeAudio(ctx, tx, target, now, len(pieces["sync_off"]) > 0)
		}
		return err
	})
	if err == nil && cleared {
		s.audioWalk.forgetRetry(target.UID, target.ID)
	}
	if err == nil && offer {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// HandBackAudio asks Python to finish one save: the saver stored the pieces, but
// their conversation also holds audio it may not list. Unanswered, the lease
// ends and the saver claims the session again.
func (s *Store) HandBackAudio(ctx context.Context, a queue.Admitting, id string, now time.Time) error {
	if err := a.Err(); err != nil {
		return err
	}
	if s.Audio == nil {
		return errors.New("no audio dispatcher")
	}
	target := AudioTarget{UID: a.Tenant(), ID: id, Retry: now}
	err := s.pool.QueryRow(ctx, `UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2
		AND deleted_at IS NULL AND audio_retry_at IS NOT NULL RETURNING flushed,COALESCE(last_result_at,last_chunk_at)`,
		target.UID, id, now.Add(AudioRetry)).Scan(&target.Revision, &target.Published)
	if errors.Is(err, pgx.ErrNoRows) {
		return session.ErrAbsent
	}
	if err == nil {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// freeAudio ends a session's save, or keeps it owed when there are pieces that
// no save has settled. It reports whether to ask for their save now, and
// whether the session's audio_retry_at was cleared to NULL. A save that found
// storage off keeps its lease, because asking again at once would give the same answer.
func (s *Store) freeAudio(ctx context.Context, tx pgx.Tx, target AudioTarget, now time.Time, off bool) (offer, cleared bool, err error) {
	var more bool
	err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM sessions s JOIN session_chunks c ON `+unsavedAudio+`
		WHERE s.uid=$1 AND s.session_id=$2 AND c.audio_state IS NULL)`, target.UID, target.ID).Scan(&more)
	if err != nil {
		return false, false, err
	}
	var next *time.Time
	if more {
		next = &now
		if offer = s.offersAudio() && !off; offer || off {
			next = nonzero(now.Add(AudioRetry))
		}
	}
	_, err = tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2", target.UID, target.ID, next)
	return offer, next == nil, err
}
