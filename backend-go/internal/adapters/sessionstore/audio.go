package sessionstore

import (
	"bytes"
	"context"
	"crypto/sha256"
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
	tag, err := tx.Exec(ctx, `UPDATE sessions s SET audio_retry_at=$3 WHERE s.uid=$1 AND s.session_id=$2
		AND (s.audio_retry_at IS NULL OR s.audio_retry_at<=$4) AND EXISTS (SELECT FROM session_chunks c WHERE `+unsavedAudio+`)`,
		row.UID, row.ID, next, now)
	return offer && tag.RowsAffected() == 1, err
}

// offersAudio reports whether to ask Python for a save as soon as it is owed.
func (s *Store) offersAudio() bool { return s.Audio != nil && !s.AudioPull }

// AudioLeaveOut holds the owner and recording digests for one saver request.
type AudioLeaveOut struct {
	Owners, Recordings [][]byte
}

var errNoLeaveOut = errors.New("audio leave-out list required")

func (l AudioLeaveOut) empty() bool { return len(l.Owners)+len(l.Recordings) == 0 }

func (l AudioLeaveOut) excludes(uid, id, conversation string) bool {
	has := func(items [][]byte, key string) bool {
		sum := sha256.Sum256([]byte(key))
		return slices.ContainsFunc(items, func(item []byte) bool { return bytes.Equal(item, sum[:]) })
	}
	return has(l.Owners, uid) || has(l.Recordings, uid+"/"+id) ||
		(conversation != "" && has(l.Recordings, uid+"/"+conversation))
}

// Every selection of one claim uses the same snapshot of the file. OverdueAudio has no list.
const audioAllowed = `($4 OR (
	NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND p.refused)
	AND sha256(convert_to(s.uid,'UTF8')) NOT IN (SELECT unnest($5::bytea[]))
	AND sha256(convert_to(s.uid||'/'||s.session_id,'UTF8')) NOT IN (SELECT unnest($6::bytea[]))
	AND (s.conversation_id IS NULL OR sha256(convert_to(s.uid||'/'||s.conversation_id,'UTF8')) NOT IN (SELECT unnest($6::bytea[])))
))`

// OverdueAudio claims the sessions whose save was never answered. It and
// OwedAudio read the whole sessions table, so call them about once a minute.
func (s *Store) OverdueAudio(ctx context.Context, now time.Time) ([]AudioTarget, error) {
	return s.claimAudio(ctx, now, time.Time{}, audioRetryPage, nil)
}

// microsecondGeneration is the first object generation that is an upload time in microseconds (2001-09-09).
const microsecondGeneration = 1_000_000_000_000_000

// PromoteExpiringAudio moves due saves forward by the age of their oldest unheld copy. What the saver may not claim
// stays where it is: moved to the front, every later claim would check it again before reaching any work.
// Recheck the lease on the update in case a saver claimed the session during the scan.
func (s *Store) PromoteExpiringAudio(ctx context.Context, now, before time.Time, list AudioLeaveOut) (int64, error) {
	if list.empty() {
		return 0, errNoLeaveOut
	}
	tag, err := s.pool.Exec(ctx, `WITH copies AS (
		SELECT s.uid,s.session_id,min(CASE WHEN c.object_generation>$3::bigint
			THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END) AS oldest
		FROM sessions s JOIN session_chunks c ON `+unsavedAudio+`
		WHERE s.audio_retry_at<=$1 AND s.deleted_at IS NULL AND NOT COALESCE(c.metadata ? 'held_copy',false)
			AND `+audioAllowed+`
		GROUP BY s.uid,s.session_id
	)
	UPDATE sessions s SET audio_retry_at=c.oldest FROM copies c
	WHERE s.uid=c.uid AND s.session_id=c.session_id AND s.deleted_at IS NULL
		AND s.audio_retry_at<=$1 AND c.oldest<$2 AND c.oldest<s.audio_retry_at`, now, before, microsecondGeneration, false, list.Owners, list.Recordings)
	return tag.RowsAffected(), err
}

// ClaimAudio leases a batch for the saver. It scans twice, so claims must be large and rare.
//
// The saver has a daily budget, so days that went unsaved are caught up beside new recordings, not before them. Three
// of four places go to what was published in the last day, longest owed first, and the rest to the longest owed of all.
func (s *Store) ClaimAudio(ctx context.Context, now time.Time, limit int, list AudioLeaveOut) ([]AudioTarget, error) {
	if list.empty() {
		return nil, errNoLeaveOut
	}
	recent, err := s.claimAudio(ctx, now, now.Add(-24*time.Hour), limit-limit/4, &list)
	if err != nil {
		return nil, err
	}
	// A failure here leaves the leases above to expire.
	oldest, err := s.claimAudio(ctx, now, time.Time{}, limit-len(recent), &list)
	return append(recent, oldest...), err
}

// Walk in retry order so only the candidates needed to fill the batch pay for digest checks.
// Recheck eligibility under the row lock before granting the lease.
func (s *Store) claimAudio(ctx context.Context, now, since time.Time, limit int, list *AudioLeaveOut) ([]AudioTarget, error) {
	var owners, recordings [][]byte
	if list != nil {
		owners, recordings = list.Owners, list.Recordings
	}
	rows, err := s.pool.Query(ctx, `WITH due AS (
			SELECT q.uid,q.session_id FROM (
				SELECT uid,session_id,audio_retry_at FROM sessions
				WHERE audio_retry_at<=$1 AND COALESCE(last_result_at,last_chunk_at)>=$7 AND deleted_at IS NULL
				ORDER BY audio_retry_at
			) q CROSS JOIN LATERAL (
				SELECT FROM sessions s WHERE s.uid=q.uid AND s.session_id=q.session_id
					AND s.audio_retry_at<=$1 AND COALESCE(s.last_result_at,s.last_chunk_at)>=$7 AND s.deleted_at IS NULL
					AND `+audioAllowed+`
				FOR NO KEY UPDATE SKIP LOCKED
			) eligible ORDER BY q.audio_retry_at LIMIT $2
		), claimed AS (
			UPDATE sessions s SET audio_retry_at=$1::timestamptz+$3::interval
			FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
			RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published
		)
		SELECT uid,session_id,flushed,published FROM claimed`, now, limit, AudioRetry, list == nil, owners, recordings, since)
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
func (s *Store) UnsavedAudio(ctx context.Context, a queue.Admitting, id string, after session.IdempotencyKey, limit int, list AudioLeaveOut) (session.Session, []session.Chunk, error) {
	if err := a.Err(); err != nil {
		return session.Session{}, nil, err
	}
	row, _, err := readSession(ctx, s.pool, a.Tenant(), id, false)
	if err != nil {
		return row, nil, err
	}
	if !row.DeletedAt.IsZero() || row.ConversationID == "" || row.Flushed == 0 || row.Kind != session.ExternalUpload || list.excludes(a.Tenant(), id, row.ConversationID) {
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
func (s *Store) SettleAudio(ctx context.Context, a queue.Admitting, id string, pieces map[string][]string, finished bool, now time.Time, list AudioLeaveOut) error {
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
		var conversation string
		err := tx.QueryRow(ctx, `SELECT flushed,COALESCE(conversation_id,'') FROM sessions WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL FOR NO KEY UPDATE`,
			target.UID, id).Scan(&target.Revision, &conversation)
		if errors.Is(err, pgx.ErrNoRows) {
			return session.ErrAbsent
		}
		if err != nil {
			return err
		}
		if list.excludes(target.UID, id, conversation) {
			return session.ErrAbsent
		}
		for state, keys := range pieces {
			if _, err = tx.Exec(ctx, `UPDATE session_chunks SET audio_state=$3 WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($4)
				AND state='complete' AND audio_state IS DISTINCT FROM $3 AND audio_state IS DISTINCT FROM 'saved'`, target.UID, id, state, keys); err != nil {
				return err
			}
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

// HandBackAudio asks Python to finish one save: the saver stored the pieces, but
// their conversation also holds audio it may not list. Unanswered, the lease
// ends and the saver claims the session again.
func (s *Store) HandBackAudio(ctx context.Context, a queue.Admitting, id string, now time.Time, list AudioLeaveOut) error {
	if err := a.Err(); err != nil {
		return err
	}
	if s.Audio == nil {
		return errors.New("no audio dispatcher")
	}
	target := AudioTarget{UID: a.Tenant(), ID: id, Retry: now}
	err := s.pool.QueryRow(ctx, `UPDATE sessions s SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2
		AND deleted_at IS NULL AND audio_retry_at IS NOT NULL
		AND `+audioAllowed+`
		RETURNING flushed,COALESCE(last_result_at,last_chunk_at)`,
		target.UID, id, now.Add(AudioRetry), !s.AudioPull, list.Owners, list.Recordings).Scan(&target.Revision, &target.Published)
	if errors.Is(err, pgx.ErrNoRows) {
		return session.ErrAbsent
	}
	if err == nil {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// freeAudio ends a session's save, or keeps it owed when there are pieces that
// no save has settled. It reports whether to ask for their save now.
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
	_, err = tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2", target.UID, target.ID, next)
	return offer, err
}
