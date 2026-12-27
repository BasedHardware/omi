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

// excludes reports whether the owner or any of these names of the recording is listed.
func (l AudioLeaveOut) excludes(uid string, names ...string) bool {
	has := func(items [][]byte, key string) bool {
		sum := sha256.Sum256([]byte(key))
		return slices.ContainsFunc(items, func(item []byte) bool { return bytes.Equal(item, sum[:]) })
	}
	return has(l.Owners, uid) || slices.ContainsFunc(names, func(name string) bool { return name != "" && has(l.Recordings, uid+"/"+name) })
}

// args are the parameters $1 to $3 of audioAllowed, and the statement's own from $4.
func (l AudioLeaveOut) args(own ...any) []any {
	return append([]any{l.empty(), l.Owners, l.Recordings}, own...)
}

// audioAllowed is a session the saver may have. Every selection of one claim uses the same snapshot of the file.
// An empty list allows all: only a worker without the file has one.
const audioAllowed = `($1 OR (
	NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND p.refused)
	AND sha256(convert_to(s.uid,'UTF8')) NOT IN (SELECT unnest($2::bytea[]))
	AND sha256(convert_to(s.uid||'/'||s.session_id,'UTF8')) NOT IN (SELECT unnest($3::bytea[]))
	AND (s.conversation_id IS NULL OR sha256(convert_to(s.uid||'/'||s.conversation_id,'UTF8')) NOT IN (SELECT unnest($3::bytea[])))
))`

// OverdueAudio claims the sessions whose save was never answered. It and
// OwedAudio read the whole sessions table, so call them about once a minute.
func (s *Store) OverdueAudio(ctx context.Context, now time.Time) ([]AudioTarget, error) {
	return s.claimAudio(ctx, now, time.Time{}, audioRetryPage, AudioLeaveOut{})
}

// microsecondGeneration is the first object generation that is an upload time in microseconds (2001-09-09).
const microsecondGeneration = 1_000_000_000_000_000

// audioPromotionLimit is how many saves one pass moves: more than the savers take until the next one.
const audioPromotionLimit, audioPromotionBatch = 10_000, 1000

// audioPromotionRest keeps a save that ended without an answer from returning to the front every hour, where a few
// that never succeed would take every place.
const audioPromotionRest = 6 * time.Hour

// PromoteExpiringAudio moves due saves forward by the age of their oldest unheld copy uploaded from from until before,
// the ones that expire first first. An older copy is gone. What the saver may not claim stays where it is: moved to
// the front, every later claim would check it again before reaching any work.
func (s *Store) PromoteExpiringAudio(ctx context.Context, now, from, before time.Time, list AudioLeaveOut) (int64, error) {
	if list.empty() {
		return 0, errNoLeaveOut
	}
	moves, err := s.expiringAudio(ctx, now, from, before, audioPromotionLimit, list)
	if err != nil {
		return 0, err
	}
	var moved int64
	for batch := range slices.Chunk(moves, audioPromotionBatch) {
		n, err := s.moveAudio(ctx, now, batch)
		if moved += n; err != nil {
			return moved, err
		}
	}
	return moved, nil
}

type audioMove struct {
	uid, id string
	oldest  time.Time
}

// expiringAudio locks nothing.
func (s *Store) expiringAudio(ctx context.Context, now, from, before time.Time, limit int, list AudioLeaveOut) ([]audioMove, error) {
	rows, err := s.pool.Query(ctx, `SELECT s.uid,s.session_id,c.oldest FROM sessions s CROSS JOIN LATERAL (
			SELECT min(uploaded) AS oldest FROM (
				SELECT CASE WHEN c.object_generation>$8::bigint THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END AS uploaded
				FROM session_chunks c WHERE `+unsavedAudio+` AND NOT COALESCE(c.metadata ? 'held_copy',false)
			) copies WHERE uploaded>=$5
		) c WHERE s.audio_retry_at<=$4 AND s.deleted_at IS NULL AND `+audioAllowed+` AND c.oldest<$6 AND c.oldest<s.audio_retry_at
		ORDER BY c.oldest LIMIT $7`, list.args(now.Add(-audioPromotionRest), from, before, limit, int64(microsecondGeneration))...)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (m audioMove, err error) {
		return m, r.Scan(&m.uid, &m.id, &m.oldest)
	})
}

// moveAudio locks a few rows and waits for none, so no publication or deletion waits long or deadlocks with it.
// A save claimed since the scan stays claimed.
func (s *Store) moveAudio(ctx context.Context, now time.Time, moves []audioMove) (int64, error) {
	uids, ids, oldest := make([]string, len(moves)), make([]string, len(moves)), make([]time.Time, len(moves))
	for i, m := range moves {
		uids[i], ids[i], oldest[i] = m.uid, m.id, m.oldest
	}
	tag, err := s.pool.Exec(ctx, `WITH free AS (
			SELECT s.uid,s.session_id,m.oldest FROM unnest($1::text[],$2::text[],$3::timestamptz[]) AS m(uid,session_id,oldest)
			JOIN sessions s USING (uid,session_id) WHERE s.audio_retry_at<=$4 AND m.oldest<s.audio_retry_at AND s.deleted_at IS NULL
			ORDER BY s.uid,s.session_id FOR NO KEY UPDATE OF s SKIP LOCKED
		)
		UPDATE sessions s SET audio_retry_at=free.oldest FROM free WHERE s.uid=free.uid AND s.session_id=free.session_id`, uids, ids, oldest, now)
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
	recent, err := s.claimAudio(ctx, now, now.Add(-24*time.Hour), limit-limit/4, list)
	if err != nil {
		return nil, err
	}
	// A failure here leaves the leases above to expire.
	oldest, err := s.claimAudio(ctx, now, time.Time{}, limit-len(recent), list)
	return append(recent, oldest...), err
}

// Walk in retry order so only the candidates needed to fill the batch pay for digest checks.
// Recheck eligibility under the row lock before granting the lease.
func (s *Store) claimAudio(ctx context.Context, now, since time.Time, limit int, list AudioLeaveOut) ([]AudioTarget, error) {
	rows, err := s.pool.Query(ctx, `WITH due AS (
			SELECT q.uid,q.session_id FROM (
				SELECT uid,session_id,audio_retry_at FROM sessions
				WHERE audio_retry_at<=$4 AND COALESCE(last_result_at,last_chunk_at)>=$7 AND deleted_at IS NULL
				ORDER BY audio_retry_at
			) q CROSS JOIN LATERAL (
				SELECT FROM sessions s WHERE s.uid=q.uid AND s.session_id=q.session_id
					AND s.audio_retry_at<=$4 AND COALESCE(s.last_result_at,s.last_chunk_at)>=$7 AND s.deleted_at IS NULL
					AND `+audioAllowed+`
				FOR NO KEY UPDATE SKIP LOCKED
			) eligible ORDER BY q.audio_retry_at LIMIT $5
		), claimed AS (
			UPDATE sessions s SET audio_retry_at=$4::timestamptz+$6::interval
			FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
			RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published
		)
		SELECT uid,session_id,flushed,published FROM claimed`, list.args(now, limit, AudioRetry, since)...)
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
// What the list leaves out is never saved, so it is not owed either.
func (s *Store) OwedAudio(ctx context.Context, list AudioLeaveOut) (n int64, oldestSeconds float64, err error) {
	err = s.pool.QueryRow(ctx, `SELECT count(*),
		GREATEST(0,EXTRACT(EPOCH FROM now()-min(COALESCE(last_result_at,last_chunk_at))))::float8
		FROM sessions s WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL AND `+audioAllowed, list.args()...).Scan(&n, &oldestSeconds)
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
// asked for at once. An unfinished one stays owed and is retried. into is the
// conversation the audio is saved in, when a merge made that another one.
func (s *Store) SettleAudio(ctx context.Context, a queue.Admitting, id, into string, pieces map[string][]string, finished bool, now time.Time, list AudioLeaveOut) error {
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
		if list.excludes(target.UID, id, conversation, into) {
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
	err := s.pool.QueryRow(ctx, `UPDATE sessions s SET audio_retry_at=$6 WHERE uid=$4 AND session_id=$5
		AND deleted_at IS NULL AND audio_retry_at IS NOT NULL
		AND `+audioAllowed+`
		RETURNING flushed,COALESCE(last_result_at,last_chunk_at)`,
		list.args(target.UID, id, now.Add(AudioRetry))...).Scan(&target.Revision, &target.Published)
	if errors.Is(err, pgx.ErrNoRows) {
		return session.ErrAbsent
	}
	if err == nil {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// freeAudio ends a session's save, or keeps it owed when there are pieces that
// no save has settled. It reports whether to ask for their save now. The saver
// finds the rest of a long recording at the place its publication had, not behind
// everything published since.
func (s *Store) freeAudio(ctx context.Context, tx pgx.Tx, target AudioTarget, now time.Time) (offer bool, err error) {
	var more bool
	var place time.Time
	err = tx.QueryRow(ctx, `SELECT LEAST($3,COALESCE(s.last_result_at,s.last_chunk_at)),EXISTS (SELECT FROM session_chunks c WHERE `+unsavedAudio+`
		AND c.audio_state IS NULL) FROM sessions s WHERE s.uid=$1 AND s.session_id=$2`, target.UID, target.ID, now).Scan(&place, &more)
	if err != nil {
		return false, err
	}
	var next *time.Time
	if more {
		next = &place
		if offer = s.offersAudio(); offer {
			next = nonzero(now.Add(AudioRetry))
		}
	}
	_, err = tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2", target.UID, target.ID, next)
	return offer, err
}
