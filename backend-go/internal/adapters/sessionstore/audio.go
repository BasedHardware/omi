package sessionstore

import (
	"bytes"
	"cmp"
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
	// audioPlaceAge bounds how long a claim may skip what an earlier one walked past. Shorter than AudioRetry, so
	// a session claimed now is not back before the next walk from the start.
	audioPlaceAge  = 10 * time.Minute
	audioPlacePage = 64
	// audioMarkSlack covers the time between a settle's clock and its row lock, and two processes' clocks. A save that is
	// due by then was asked for during this one: the save's own lease ends AudioRetry after it began.
	audioMarkSlack = 30 * time.Second

	// transcribed is a chunk whose speech its session may publish. A blocked phone retry settled after its
	// conversation stopped taking speech, so neither its words nor its audio belong there.
	transcribed = `c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)`
	// unsavedAudio is a published piece of s whose audio is not settled. A piece whose text was not in the
	// conversation, whose name holds other audio, or whose conversation has cloud sync off or lists no
	// saved audio, is looked at again whenever its session is saved. A piece due for erasure or erased
	// is not saved: its owner had switched storage off, and switching it on again does not take that back.
	unsavedAudio = `c.uid=s.uid AND c.session_id=s.session_id AND ` + transcribed + ` AND COALESCE(c.result_revision,0)<=s.flushed
		AND c.staging_purge_at IS NULL AND c.object_uri IS NOT NULL AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))`
	// storedAudio is a settled piece of s that can have stored audio: it is recorded, or its staged copy was missing after
	// an earlier save stored it and died.
	storedAudio = `c.uid=s.uid AND c.session_id=s.session_id AND ` + transcribed + ` AND c.audio_state IN ('saved','staged_missing')`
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

// OweCutAudio makes the sessions of these conversations owe a save now, because their owner deleted a part of what they
// recorded. Only a session that can have stored audio is marked, so this starts no first save. One that is due earlier
// stays due then, and one that is being saved is due again: that save can have looked at the deletions before this one.
func (s *Store) OweCutAudio(ctx context.Context, a queue.Admitting, conversations []string, now time.Time) error {
	if err := a.Err(); err != nil {
		return err
	}
	_, err := s.pool.Exec(ctx, `UPDATE sessions s SET audio_retry_at=$3 WHERE s.uid=$1 AND s.conversation_id=ANY($2) AND s.deleted_at IS NULL
		AND (s.audio_retry_at IS NULL OR s.audio_retry_at>$3) AND EXISTS (SELECT FROM session_chunks c WHERE `+storedAudio+`)`,
		a.Tenant(), conversations, now)
	return err
}

// offersAudio reports whether to ask Python for a save as soon as it is owed.
func (s *Store) offersAudio() bool {
	return s.Audio != nil && !s.AudioPull && s.DeletionRequests != nil
}

// AudioLeaveOut holds the owner and recording digests for one saver request.
type AudioLeaveOut struct {
	Owners, Recordings [][]byte
}

var errNoLeaveOut = errors.New("audio leave-out list required")

func (l AudioLeaveOut) empty() bool { return len(l.Owners)+len(l.Recordings) == 0 }

func (l AudioLeaveOut) equal(other AudioLeaveOut) bool {
	return slices.EqualFunc(l.Owners, other.Owners, bytes.Equal) && slices.EqualFunc(l.Recordings, other.Recordings, bytes.Equal)
}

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

// ClaimAudio drains the catch-up window through Jan 6 and then a rolling
// three-day horizon. When the horizon crosses the bucket cutover, even a
// seven-day-old copy can disappear at the cutover. Earlier writes always
// expire first (or together). Outside the horizon keep the fresh/old split.
func (s *Store) ClaimAudio(ctx context.Context, now time.Time, limit int, list AudioLeaveOut) ([]AudioTarget, error) {
	if list.empty() {
		return nil, errNoLeaveOut
	}
	// Whole steps, so that claims a minute apart have the same cutoff and can share a place.
	horizon := now.Add(72 * time.Hour).Truncate(audioPlaceAge)
	catchUp := time.Date(2027, 1, 7, 0, 0, 0, 0, time.UTC)
	if horizon.Before(catchUp) {
		horizon = catchUp
	}
	age := 14 * 24 * time.Hour
	if !horizon.Before(time.Date(2027, 1, 11, 18, 0, 0, 0, time.UTC)) {
		age /= 2
	}
	from, until, err := s.waitingAudio(ctx, now, horizon.Add(-age), list)
	if err != nil {
		return nil, err
	}
	urgent, err := s.leaseAudio(ctx, now, limit, expiringAudio, list, until, from)
	if err != nil || len(urgent) == limit {
		return urgent, err
	}
	left := limit - len(urgent)
	recent, err := s.claimAudio(ctx, now, now.Add(-24*time.Hour), left-left/4, list)
	if err != nil {
		return nil, err
	}
	oldest, err := s.claimAudio(ctx, now, time.Time{}, left-len(recent), list)
	return append(append(urgent, recent...), oldest...), err
}

// Walk the partial age index up to LIMIT. Only a candidate's own siblings
// need checking. Select one representative so a long session takes one slot.
// $7 and $8 are the range of ages waitingAudio found.
const expiringAudio = `SELECT s.uid,s.session_id,` + copyWritten + ` AS priority
    FROM session_chunks c CROSS JOIN LATERAL (
        SELECT s.uid,s.session_id FROM sessions s
        WHERE s.audio_retry_at<=$4 AND s.deleted_at IS NULL
          AND s.uid=c.uid AND s.session_id=c.session_id AND COALESCE(c.result_revision,0)<=s.flushed
          AND ` + audioAllowed + `
          AND c.chunk_key=(SELECT c.chunk_key FROM session_chunks c WHERE ` + unsavedAudio + `
              ORDER BY ` + copyWritten + `,c.chunk_key LIMIT 1)
        LIMIT 1 FOR NO KEY UPDATE OF s SKIP LOCKED
    ) s
    WHERE ` + agingAudio + ` AND ` + copyWritten + `<$7 AND ` + copyWritten + `>=$8 ORDER BY priority LIMIT $5`

// agingAudio is a piece in the partial age index.
const agingAudio = transcribed + ` AND c.staging_purge_at IS NULL AND c.object_uri IS NOT NULL
      AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))`

// audioPlace is what one walk over the ages learned: no piece older than from has a session that waits for a save or
// is due for one before end. This process alone keeps it. A session queued behind it later, by a new publication or a
// hand-back, is found at end, when the next claim walks from the oldest piece again.
type audioPlace struct {
	list              AudioLeaveOut
	cutoff, from, end time.Time
}

// waitingAudio returns the range of ages in which a claim has to look. Most old pieces belong to sessions that owe no
// save, and walking past millions of them takes seconds, so a claim starts at the first waiting session the last one
// saw. A session another claim has locked still waits. Another list, another cutoff, the end of the place and a restart
// start from the oldest piece.
func (s *Store) waitingAudio(ctx context.Context, now, cutoff time.Time, list AudioLeaveOut) (from, until time.Time, err error) {
	s.audioMu.Lock()
	place := s.audioPlace
	s.audioMu.Unlock()
	if !now.Before(place.end) || !cutoff.Equal(place.cutoff) || !list.equal(place.list) {
		place = audioPlace{list: list, cutoff: cutoff, end: now.Add(audioPlaceAge)}
	}
	query, args := waitingPieces, list.args(place.end, audioPlacePage, cutoff)
	if !place.from.IsZero() {
		query, args = query+` AND `+copyWritten+`>=$7`, append(args, place.from)
	}
	rows, err := s.pool.Query(ctx, query+` ORDER BY written LIMIT $5`, args...)
	if err != nil {
		return from, until, err
	}
	type piece struct{ Written, Retry time.Time }
	seen, err := pgx.CollectRows(rows, pgx.RowToStructByPos[piece])
	if err != nil {
		return from, until, err
	}
	place.from, until = cutoff, cutoff
	if len(seen) > 0 {
		last := seen[len(seen)-1].Written
		if len(seen) == audioPlacePage {
			place.from = last // More may follow, so nothing is known beyond it.
		} else {
			until = last.Add(time.Microsecond)
		}
	}
	for _, p := range seen {
		if !p.Retry.After(now) {
			place.from = p.Written
			break
		}
		if p.Retry.Before(place.end) {
			place.end = p.Retry
		}
	}
	s.audioMu.Lock()
	s.audioPlace = place
	s.audioMu.Unlock()
	return place.from, until, nil
}

// waitingPieces has no lower bound of its own. A walk from the oldest piece needs none, and without it PostgreSQL
// expects many pieces and keeps the sessions it has looked up, instead of reading one again for each of its pieces.
const waitingPieces = `SELECT ` + copyWritten + ` AS written,s.audio_retry_at FROM session_chunks c JOIN sessions s USING (uid,session_id)
	WHERE ` + agingAudio + ` AND s.audio_retry_at<$4 AND s.deleted_at IS NULL AND ` + audioAllowed + ` AND ` + copyWritten + `<$6`

// claimAudio leases owed sessions published since then, in retry order.
func (s *Store) claimAudio(ctx context.Context, now, since time.Time, limit int, list AudioLeaveOut) ([]AudioTarget, error) {
	return s.leaseAudio(ctx, now, limit, `SELECT s.uid,s.session_id,s.audio_retry_at AS priority FROM sessions s
        WHERE s.audio_retry_at<=$4 AND COALESCE(s.last_result_at,s.last_chunk_at)>=$7 AND s.deleted_at IS NULL AND `+audioAllowed+`
        ORDER BY priority LIMIT $5 FOR NO KEY UPDATE OF s SKIP LOCKED`, list, since)
}

// leaseAudio runs due with audioAllowed's parameters, then now ($4), limit ($5) and its own bounds from $7. A session with
// an upload that its owner asked to delete owes no save any more, and takes up a place in this answer only. Without
// anybody to ask about those requests nothing is leased.
func (s *Store) leaseAudio(ctx context.Context, now time.Time, limit int, due string, list AudioLeaveOut, bounds ...any) ([]AudioTarget, error) {
	if limit == 0 {
		return nil, nil
	}
	if s.DeletionRequests == nil {
		return nil, errNoDeletionRequests
	}
	rows, err := s.pool.Query(ctx, `WITH due AS (`+due+`), claimed AS (
			UPDATE sessions s SET audio_retry_at=CASE WHEN NOT EXISTS (SELECT FROM session_chunks c
				WHERE c.uid=s.uid AND c.session_id=s.session_id AND `+askedToDelete+`) THEN $4::timestamptz+$6::interval END
			FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
			RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published,due.priority,s.audio_retry_at
		)
		SELECT uid,session_id,flushed,published FROM claimed WHERE audio_retry_at IS NOT NULL ORDER BY priority`, list.args(append([]any{now, limit, AudioRetry}, bounds...)...)...)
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

// AudioPiece is a published piece of a session. Saved means that its audio is recorded.
type AudioPiece struct {
	session.Chunk
	Saved bool
}

// UnsavedAudio returns a page of one session's published pieces without saved
// audio, in key order, or with saved also those that have it or can have it: a save has to look at them again once their
// owner deleted a part of the recording. A deleted, unpublished or record session is absent, and so is one that is left out or whose
// owner asked to delete an upload in it.
func (s *Store) UnsavedAudio(ctx context.Context, a queue.Admitting, id string, after session.IdempotencyKey, limit int, saved bool, list AudioLeaveOut) (session.Session, []AudioPiece, error) {
	if err := a.Err(); err != nil {
		return session.Session{}, nil, err
	}
	if s.DeletionRequests == nil {
		return session.Session{}, nil, errNoDeletionRequests
	}
	row, _, err := readSession(ctx, s.pool, a.Tenant(), id, false)
	if err != nil {
		return row, nil, err
	}
	if !row.DeletedAt.IsZero() || row.ConversationID == "" || row.Flushed == 0 || row.Kind != session.ExternalUpload || list.excludes(a.Tenant(), id, row.ConversationID) {
		return row, nil, session.ErrAbsent
	}
	if err = s.refuseAskedAway(ctx, s.pool, a.Tenant(), id); err != nil {
		if errors.Is(err, session.ErrAbsent) { // Else it would be claimed again and again.
			_, execErr := s.pool.Exec(ctx, "UPDATE sessions SET audio_retry_at=NULL WHERE uid=$1 AND session_id=$2", a.Tenant(), id)
			err = cmp.Or(execErr, err)
		}
		return row, nil, err
	}
	rows, err := s.pool.Query(ctx, "SELECT "+chunkColumns+`,c.audio_state IS NOT DISTINCT FROM 'saved'
		FROM sessions s JOIN session_chunks c ON (`+unsavedAudio+`) OR ($5 AND `+storedAudio+`)
		WHERE s.uid=$1 AND s.session_id=$2 AND c.chunk_key>$3 ORDER BY c.chunk_key LIMIT $4`, a.Tenant(), id, after, limit, saved)
	if err != nil {
		return row, nil, err
	}
	pieces, err := pgx.CollectRows(rows, func(r pgx.CollectableRow) (AudioPiece, error) {
		var p AudioPiece
		return p, r.Scan(append(chunkFields(&p.Chunk), &p.Saved)...)
	})
	return row, pieces, err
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

// RecordedPieces returns those of the keys whose audio is recorded as saved, also when the session is left out or
// deleted by now: what a save wrote for any other piece belongs to nobody then.
func (s *Store) RecordedPieces(ctx context.Context, a queue.Admitting, id string, keys []string) ([]string, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, "SELECT chunk_key FROM session_chunks WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($3) AND audio_state='saved'",
		a.Tenant(), id, keys)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowTo[string])
}

// SettleAudio records what one save did with each piece. A finished save frees
// the session's slot; if pieces were published while it ran, the next save is
// asked for at once. An unfinished one stays owed and is retried, also when nothing was owed before it recorded a piece:
// a save looks for deletions once more after that, and the next one does it for a save that died. into is the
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
		if err := lockDeletionRequests(ctx, tx, target.UID); err != nil {
			return err
		}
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
		if err = s.refuseAskedAway(ctx, tx, target.UID, id); err != nil {
			return err
		}
		if err = recordAudio(ctx, tx, target.UID, id, pieces, now); err != nil || !finished {
			return err
		}
		offer, err = s.freeAudio(ctx, tx, target, now)
		return err
	})
	if err == nil && offer {
		s.Audio.OfferAudio(ctx, a, target)
	}
	return err
}

// recordAudio stores the states of these pieces and, with them, that the session owes a save.
func recordAudio(ctx context.Context, tx pgx.Tx, uid, id string, pieces map[string][]string, now time.Time) error {
	for state, keys := range pieces {
		if _, err := tx.Exec(ctx, `UPDATE session_chunks SET audio_state=$3 WHERE uid=$1 AND session_id=$2 AND chunk_key=ANY($4)
			AND state='complete' AND audio_state IS DISTINCT FROM $3 AND audio_state IS DISTINCT FROM 'saved'`, uid, id, state, keys); err != nil {
			return err
		}
	}
	if len(pieces) == 0 {
		return nil
	}
	_, err := tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2 AND audio_retry_at IS NULL", uid, id, now.Add(AudioRetry))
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
// no save has settled or when OweCutAudio asked for another one meanwhile. It
// reports whether to ask for the pieces' save now.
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
	_, err = tx.Exec(ctx, `UPDATE sessions SET audio_retry_at=COALESCE($3::timestamptz,CASE WHEN audio_retry_at<=$4 THEN audio_retry_at END)
		WHERE uid=$1 AND session_id=$2`, target.UID, target.ID, next, now.Add(audioMarkSlack))
	return offer, err
}
