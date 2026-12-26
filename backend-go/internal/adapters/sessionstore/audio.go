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
	// audioMarkTries is how many claims in a row may settle nothing before a marked session loses its place.
	audioMarkTries = "8"
	// audioClaimOrder is the place of a session in the queue. It is also the first key of audio_owed_index.sql, so the
	// number is written into the statement: with a parameter there a prepared statement could not use that index.
	audioClaimOrder = `CASE WHEN audio_mark_tries>=` + audioMarkTries + ` THEN audio_retry_at ELSE COALESCE(audio_mark_at,audio_retry_at) END`

	// transcribed is a chunk whose speech its session may publish. A blocked phone retry settled after its
	// conversation stopped taking speech, so neither its words nor its audio belong there.
	transcribed = `c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)`
	// unsavedAudio is a published piece of s whose audio is not settled. A piece whose text was not in the
	// conversation, whose name holds other audio, or whose conversation has cloud sync off or lists no
	// saved audio, is looked at again whenever its session is saved. A piece due for erasure or erased
	// is not saved: its owner had switched storage off, and switching it on again does not take that back.
	unsavedAudio = `c.uid=s.uid AND c.session_id=s.session_id AND ` + transcribed + ` AND COALESCE(c.result_revision,0)<=s.flushed
		AND c.staging_purge_at IS NULL AND c.object_uri IS NOT NULL AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))`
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
// or left to the saver, the session stays owed.
func (s *Store) oweAudio(ctx context.Context, tx pgx.Tx, row session.Session, now time.Time) (bool, error) {
	if row.Kind != session.ExternalUpload {
		return false, nil
	}
	next, offer := now, s.offersAudio()
	if offer {
		next = now.Add(AudioRetry)
	}
	// A marked session owes this save by itself from now on, so taking the mark back must not drop it.
	var asked bool
	err := tx.QueryRow(ctx, `WITH owed AS (
			SELECT s.uid,s.session_id,s.audio_retry_at IS NULL OR s.audio_retry_at<=$4 AS free FROM sessions s
			WHERE s.uid=$1 AND s.session_id=$2 AND EXISTS (SELECT FROM session_chunks c WHERE `+unsavedAudio+`)
		)
		UPDATE sessions s SET audio_mark_at=NULL,audio_retry_at=CASE WHEN owed.free THEN $3 ELSE s.audio_retry_at END
		FROM owed WHERE s.uid=owed.uid AND s.session_id=owed.session_id AND (owed.free OR s.audio_mark_at IS NOT NULL)
		RETURNING owed.free`,
		row.UID, row.ID, next, now).Scan(&asked)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	return offer && asked, err
}

// offersAudio reports whether to ask Python for a save as soon as it is owed.
func (s *Store) offersAudio() bool { return s.Audio != nil && !s.AudioPull }

// OverdueAudio claims the sessions whose save was never answered. It and
// OwedAudio read the whole sessions table, so call them about once a minute.
func (s *Store) OverdueAudio(ctx context.Context, now time.Time) ([]AudioTarget, error) {
	return s.claimAudio(ctx, now, time.Time{}, audioRetryPage)
}

// ClaimAudio leases a batch for the saver. It scans twice, so claims must be large and rare.
//
// The saver has a daily budget, so days that went unsaved are caught up beside new recordings, not before them. Three
// of four places go to what was published in the last day, longest owed first, and the rest to the longest owed of all.
func (s *Store) ClaimAudio(ctx context.Context, now time.Time, limit int) ([]AudioTarget, error) {
	recent, err := s.claimAudio(ctx, now, now.Add(-24*time.Hour), limit-limit/4)
	if err != nil {
		return nil, err
	}
	// A failure here leaves the leases above to expire.
	oldest, err := s.claimAudio(ctx, now, time.Time{}, limit-len(recent))
	return append(recent, oldest...), err
}

// claimAudio leases owed sessions published since then, in retry order. A marked one keeps its place through the lease,
// so a save that was not done comes back to it. Each claim costs it 10 seconds, which is under three hours of erase
// time in the scale of "mark --first", so the next marks get their turn. After audioMarkTries claims that settled
// nothing it is ordered by its lease like an unmarked one, or marks whose saves never finish would starve those.
func (s *Store) claimAudio(ctx context.Context, now, since time.Time, limit int) ([]AudioTarget, error) {
	rows, err := s.pool.Query(ctx, `WITH due AS (
			SELECT uid,session_id FROM sessions WHERE audio_retry_at<=$1 AND COALESCE(last_result_at,last_chunk_at)>=$4 AND deleted_at IS NULL
			ORDER BY `+audioClaimOrder+`
			LIMIT $2 FOR NO KEY UPDATE SKIP LOCKED
		), claimed AS (
			UPDATE sessions s SET audio_retry_at=$1::timestamptz+$3::interval,audio_mark_at=s.audio_mark_at+interval '10 seconds',
				audio_mark_tries=s.audio_mark_tries+1
			FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
			RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published
		)
		SELECT uid,session_id,flushed,published FROM claimed`, now, limit, AudioRetry, since)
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
func (s *Store) OwedAudio(ctx context.Context) (n int64, oldestSeconds float64, err error) {
	err = s.pool.QueryRow(ctx, `SELECT count(*),
		GREATEST(0,EXTRACT(EPOCH FROM now()-min(COALESCE(last_result_at,last_chunk_at))))::float8
		FROM sessions WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL`).Scan(&n, &oldestSeconds)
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
	var offer bool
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
		if err = settlePieces(ctx, tx, target, pieces); err != nil {
			return err
		}
		if finished {
			offer, err = s.freeAudio(ctx, tx, target, now)
		}
		return err
	})
	if err == nil && offer {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// settlePieces records the pieces' states. One that changes starts the count of a mark's tries anew.
func settlePieces(ctx context.Context, tx pgx.Tx, target AudioTarget, pieces map[string][]string) error {
	var settled int64
	for state, keys := range pieces {
		tag, err := tx.Exec(ctx, `UPDATE session_chunks SET audio_state=$3 WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($4)
			AND state='complete' AND audio_state IS DISTINCT FROM $3 AND audio_state IS DISTINCT FROM 'saved'`, target.UID, target.ID, state, keys)
		if err != nil {
			return err
		}
		settled += tag.RowsAffected()
	}
	if settled == 0 {
		return nil
	}
	_, err := tx.Exec(ctx, "UPDATE sessions SET audio_mark_tries=0 WHERE uid=$1 AND session_id=$2 AND audio_mark_tries>0", target.UID, target.ID)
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
// no save has settled. It reports whether to ask for their save now. A save that ran out of time leaves such pieces:
// the session keeps its mark, so undo still finds what only the mark asked for.
func (s *Store) freeAudio(ctx context.Context, tx pgx.Tx, target AudioTarget, now time.Time) (offer bool, err error) {
	var more bool
	err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM sessions s JOIN session_chunks c ON `+unsavedAudio+`
		WHERE s.uid=$1 AND s.session_id=$2 AND c.audio_state IS NULL)`, target.UID, target.ID).Scan(&more)
	if err != nil {
		return false, err
	}
	var next *time.Time
	if more {
		next = &now
		if offer = s.offersAudio(); offer {
			next = nonzero(now.Add(AudioRetry))
		}
	}
	_, err = tx.Exec(ctx, `UPDATE sessions SET audio_retry_at=$3,audio_mark_at=CASE WHEN $3::timestamptz IS NOT NULL THEN audio_mark_at END
		WHERE uid=$1 AND session_id=$2`, target.UID, target.ID, next)
	return offer, err
}
