package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// PublicationTarget identifies an owner and session due for publication.
type PublicationTarget struct {
	UID, ID string
}

const noActiveChunks = `NOT EXISTS(SELECT 1 FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
    AND c.state IN ('pending','reserved'))`

const publicationTargetsSQL = `SELECT uid, session_id FROM session_publication_targets($1, $2)`

// PublicationTargets lists sessions due for publication.
func (s *Store) PublicationTargets(ctx context.Context, now time.Time, limit int) ([]PublicationTarget, error) {
	rows, err := s.pool.Query(ctx, publicationTargetsSQL, now, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[PublicationTarget])
}

const unpublishedLimit = 10000

// UnpublishedSessions counts sessions whose finished text has waited over an
// hour to reach a conversation, split by whether that conversation exists yet.
// Refused and deleted work is not owed. The scan stops at unpublishedLimit.
func (s *Store) UnpublishedSessions(ctx context.Context, now time.Time) (create, update int64, err error) {
	err = s.pool.QueryRow(ctx, `SELECT count(*) FILTER (WHERE conversation_id IS NULL), count(*) FILTER (WHERE conversation_id IS NOT NULL)
		FROM (SELECT s.conversation_id FROM sessions s
			WHERE s.deleted_at IS NULL AND s.empty_at IS NULL AND s.dirty_since < $1::timestamptz-interval '1 hour'
			  AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND p.refused)
			  AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
			    AND (p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))
			      OR (p.conversation_id='' AND p.finished_at IS NULL)))
			LIMIT $2) owed`, now, unpublishedLimit).Scan(&create, &update)
	return create, update, err
}

// InitRecovery recovers a conversation target from an earlier initialization attempt.
// On ErrMissingBinding a nonempty live ID identifies a committed device match
// solely for the notice check. It does not authorize publication.
type InitRecovery interface {
	Recover(context.Context, queue.Admitting, session.Session) (session.Conversation, error)
}

const sessionColumns = `uid,session_id,COALESCE(conversation_id,''),live,capture_start_s,capture_end_s,last_chunk_at,
dirty_since,last_result_at,revision,flushed,deleted_at,summary_at,initialize_started_at,COALESCE(protection_level,''),first_flush_started_at,conversation_version,empty_at IS NOT NULL,revision=0 AND ` + noActiveChunks + `,
kind,record_ranges,finish,finished_at,journal_generation,target_conversation_id,` + noActiveChunks

func readSession(ctx context.Context, db database, uid, id string, lock bool) (session.Session, bool, error) {
	var row session.Session
	var dirty, latest, deleted, summary, init, firstFlush, version, finished *time.Time
	var ranges, finish []byte
	q := "SELECT " + sessionColumns + " FROM sessions s WHERE uid=$1 AND session_id=$2"
	if lock {
		q += " FOR NO KEY UPDATE"
	}
	err := db.QueryRow(ctx, q, uid, id).Scan(&row.UID, &row.ID, &row.ConversationID, &row.Live,
		&row.CaptureStart, &row.CaptureEnd, &row.LastChunkAt, &dirty, &latest, &row.Revision, &row.Flushed,
		&deleted, &summary, &init, &row.Protection, &firstFlush, &version, &row.Empty, &row.DrainedEmpty,
		&row.Kind, &ranges, &finish, &finished, &row.Metadata.JournalGeneration, &row.Metadata.ConversationID, &row.Drained)
	if err == nil && (json.Unmarshal(ranges, &row.RecordRanges) != nil ||
		(finish != nil && json.Unmarshal(finish, &row.Finish) != nil)) {
		err = session.ErrInvalid
	}
	row.FinishedAt = stamp(finished)
	row.DirtySince, row.LastResultAt, row.DeletedAt, row.SummaryAt = stamp(dirty), stamp(latest), stamp(deleted), stamp(summary)
	row.ConversationVersion = stamp(version)
	row.FirstFlush = firstFlush == nil && row.Flushed == 0
	if errors.Is(err, pgx.ErrNoRows) {
		err = session.ErrAbsent
	}
	return row, init != nil, err
}

// publishDue applies the debounce, except that a finished recording whose
// compute drained publishes at once.
func publishDue(now time.Time, row session.Session) bool {
	return rules.Publish(now, row.DirtySince, row.LastResultAt, row.Finish != nil, row.Drained).Due
}

// RecordFinished marks the session's current Finish as published. It is a
// no-op once marked, or after a later Finish replaced the one given.
func (s *Store) RecordFinished(ctx context.Context, a queue.Admitting, id string, finish session.Finish) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	raw, err := json.Marshal(finish)
	if err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE sessions s SET finished_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2 AND finish=$3::jsonb AND finished_at IS NULL AND deleted_at IS NULL AND `+recordPermission,
		a.Tenant(), id, string(raw))
	return tag.RowsAffected() == 1, err
}

func stamp(value *time.Time) time.Time {
	if value == nil {
		return time.Time{}
	}
	return *value
}

func nonzero(value time.Time) *time.Time {
	if value.IsZero() {
		return nil
	}
	return &value
}

// Publish must run inside the session's subject scope. It pins a SQL revision
// while writing Firestore and acknowledges precisely that revision afterward.
func (s *Store) Publish(ctx context.Context, a queue.Admitting, id string, now time.Time, writer session.ConversationWriter) error {
	if err := a.Err(); err != nil {
		return err
	}
	row, attempted, err := readSession(ctx, s.pool, a.Tenant(), id, false)
	if err != nil || !row.DeletedAt.IsZero() || row.Empty {
		return err
	}
	// An unacknowledged placeholder still needs recovery before empty cleanup.
	recoverEmpty := row.Kind == session.ExternalUpload && attempted && row.ConversationID == ""
	if row.DrainedEmpty && !recoverEmpty {
		return s.discardEmpty(ctx, a, id, writer)
	}
	if row.ConversationID == "" {
		return s.initialize(ctx, a, row, attempted, writer)
	}
	if !publishDue(now, row) {
		return nil
	}
	if row.FirstFlush {
		tag, err := s.pool.Exec(ctx, `UPDATE sessions SET first_flush_started_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$2 AND first_flush_started_at IS NULL AND deleted_at IS NULL`, a.Tenant(), id)
		if err != nil {
			return err
		}
		row.FirstFlush = tag.RowsAffected() == 1
	}
	return s.flush(ctx, a, row, now, writer)
}

func (s *Store) initialize(ctx context.Context, a queue.Admitting, row session.Session, attempted bool, writer session.ConversationWriter) error {
	var raw []byte
	var unsaved *time.Time
	err := s.pool.QueryRow(ctx, `SELECT metadata,(SELECT max(metadata->>'device_target') FROM session_chunks WHERE uid=$1 AND session_id=$2),
		(SELECT min((metadata->>'device_unsaved_since')::timestamptz) FROM session_chunks WHERE uid=$1 AND session_id=$2)
		FROM session_chunks WHERE uid=$1 AND session_id=$2
        ORDER BY received_at,chunk_key LIMIT 1`, a.Tenant(), row.ID).Scan(&raw, &row.DeviceTarget, &unsaved)
	if err != nil {
		return err
	}
	if len(raw) > 0 && json.Unmarshal(raw, &row.Metadata) != nil {
		return session.ErrInvalid
	}
	row.DeviceUnsavedSince = stamp(unsaved)
	// Keep the attempt marker durable even when the Firestore commit reply is lost.
	if !attempted {
		marked, markErr := s.markInitialization(ctx, a, &row, writer, false)
		if markErr != nil || !marked {
			return markErr
		}
		// Without its match in the query, an older worker could create over a
		// deleted recording. Keep the marker, which stops it from creating at all.
		return s.attemptInitialization(ctx, a, row, false, row.DeviceTarget != nil && *row.DeviceTarget != "", writer)
	}
	err = s.attemptInitialization(ctx, a, row, true, true, writer)
	// An attempt from before matches were saved might have had one that is now
	// deleted, so it is never made again. Live means it was acknowledged once.
	if !errors.Is(err, session.ErrInitializeAbsent) || (row.MatchesDevice() && row.DeviceTarget == nil && !row.Live) {
		return err
	}
	if row.DrainedEmpty {
		return s.discardEmpty(ctx, a, row.ID, writer)
	}
	// Renew the marker instead of clearing it. An older worker creates only when
	// it is null, and knows none of the checks this create makes.
	marked, markErr := s.markInitialization(ctx, a, &row, writer, true)
	if markErr != nil || !marked {
		return errors.Join(err, markErr)
	}
	return s.attemptInitialization(ctx, a, row, false, true, writer)
}

// attemptInitialization recovers an earlier attempt or makes one. keep leaves
// the attempt marker set after a refusal.
func (s *Store) attemptInitialization(ctx context.Context, a queue.Admitting, row session.Session, attempted, keep bool, writer session.ConversationWriter) (err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	if row.Kind == session.ExternalUpload {
		allowed, lockErr := lockInitialization(ctx, tx, row, keep)
		if lockErr != nil {
			return lockErr
		}
		if !allowed {
			return tx.Commit(ctx)
		}
		current, _, readErr := readSession(ctx, tx, row.UID, row.ID, true)
		if readErr != nil || !current.DeletedAt.IsZero() || current.Empty || current.ConversationID != "" {
			return readErr
		}
		current.Metadata, current.DeviceTarget, current.DeviceUnsavedSince = row.Metadata, row.DeviceTarget, row.DeviceUnsavedSince
		row = current
	}
	err = initializeTarget(ctx, tx, a, row, attempted, writer)
	if err == nil {
		return tx.Commit(ctx)
	}
	// Only the first call can prove there was never a commit. Any other error
	// during recovery says nothing about that earlier transaction.
	if keep || !errors.Is(err, session.ErrInitializeRefused) {
		return err
	}
	if clearErr := clearInitialization(ctx, tx, row); clearErr != nil {
		return errors.Join(err, clearErr)
	}
	return errors.Join(err, tx.Commit(ctx))
}

// Serialize creation and acknowledgement with notice enqueue and purge.
// A publisher can have passed its scope check before either one.
func lockInitialization(ctx context.Context, tx pgx.Tx, row session.Session, keep bool) (bool, error) {
	var locked, blocked bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", row.UID).Scan(&locked); err != nil {
		return false, err
	}
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)
        OR EXISTS (SELECT FROM sessions s JOIN session_privacy_purges p ON p.uid=s.uid
            AND p.conversation_id IN (s.session_id, NULLIF(s.target_conversation_id,''))
            WHERE s.uid=$1 AND s.session_id=$2)`, row.UID, row.ID).Scan(&blocked); err != nil {
		return false, err
	}
	if locked && !blocked {
		return true, nil
	}
	if keep {
		return false, nil
	}
	// No external call was made. Leave first initialization eligible on retry.
	return false, clearInitialization(ctx, tx, row)
}

func clearInitialization(ctx context.Context, tx pgx.Tx, row session.Session) error {
	_, err := tx.Exec(ctx, `UPDATE sessions SET initialize_started_at=NULL
        WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL AND conversation_id IS NULL`, row.UID, row.ID)
	return err
}

func initializeTarget(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, attempted bool, writer session.ConversationWriter) error {
	var target session.Conversation
	var err error
	if attempted {
		recoverer, ok := writer.(InitRecovery)
		if !ok {
			return session.ErrInvalid
		}
		target, err = recoverer.Recover(ctx, a, row)
	} else {
		if row.DeviceTarget != nil {
			err = deviceNotice(ctx, tx, row, session.Conversation{ID: *row.DeviceTarget, Live: true}, nil)
		}
		if err == nil {
			target, err = writer.Initialize(ctx, a, row)
		}
	}
	err = deviceNotice(ctx, tx, row, target, err)
	if errors.Is(err, session.ErrDeleted) {
		return deleteInitialization(ctx, tx, row, err)
	}
	if err != nil {
		return err
	}
	if target.ID == "" {
		return session.ErrInvalid
	}
	_, err = tx.Exec(ctx, `UPDATE sessions SET conversation_id=$3,live=$4,protection_level=NULLIF($5,''),conversation_version=$6
        WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL`, a.Tenant(), row.ID, target.ID, target.Live, target.Protection, nonzero(target.Version))
	return err
}

// A device match can outlive the native purge. A witnessed target plus
// an explicit notice is conclusive even if the document is gone.
func deviceNotice(ctx context.Context, tx pgx.Tx, row session.Session, target session.Conversation, err error) error {
	if row.Kind != session.ExternalUpload || row.Metadata.ConversationID != "" || !target.Live ||
		target.ID == "" || (err != nil && !errors.Is(err, session.ErrMissingBinding)) {
		return err
	}
	var noticed bool
	if readErr := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_privacy_purges
		WHERE uid=$1 AND conversation_id=$2 AND NOT inferred)`, row.UID, target.ID).Scan(&noticed); readErr != nil {
		return readErr
	}
	if noticed {
		return session.InitializationDeletionError{ID: row.ID}
	}
	return err
}

func deleteInitialization(ctx context.Context, tx pgx.Tx, row session.Session, err error) error {
	var deleted session.InitializationDeletionError
	if row.Kind == session.ExternalUpload && errors.As(err, &deleted) {
		// The SQL trigger skips unacknowledged sessions. Only a positive
		// witness for one of this session's purge identities can replace it.
		if deleted.ID == "" || (deleted.ID != row.ID && (row.Metadata.UntrustedCapture || deleted.ID != row.Metadata.ConversationID)) {
			return session.ErrMissingBinding
		}
		if _, purgeErr := tx.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id)
                VALUES ($1,$2) ON CONFLICT DO NOTHING`, row.UID, deleted.ID); purgeErr != nil {
			return purgeErr
		}
	}
	return markSessionDeleted(ctx, tx, row.UID, row.ID)
}

// Lock in the same order as undo (retention, then session). A block must
// wait for every Firestore replacement, even before its marker exists.
func lockPublication(ctx context.Context, tx pgx.Tx, prior session.Session) error {
	if prior.Kind != session.NativeRecord {
		return nil
	}
	var permitted bool
	if err := tx.QueryRow(ctx, `SELECT `+recordPermission+` FROM sessions s
		WHERE uid=$1 AND session_id=$2`, prior.UID, prior.ID).Scan(&permitted); err != nil {
		return err
	}
	if !permitted {
		return session.ErrRetained
	}
	return nil
}

// publishable reads the session's transcribed chunks and the upload handles they answer.
// The session interval also includes admitted chunks without a transcript result.
func publishable(ctx context.Context, tx pgx.Tx, row *session.Session) ([]rules.Captured[session.Chunk], []string, error) {
	results, err := tx.Query(ctx, `SELECT `+chunkColumns+`,c.upload_ids,COALESCE(c.result_revision,0),
		EXISTS (SELECT 1 FROM session_chunks
		    WHERE uid=$1 AND session_id=$2 AND metadata @> '{"untrusted_capture": true}')
		FROM session_chunks c
		WHERE c.uid=$1 AND c.session_id=$2 AND `+transcribed, row.UID, row.ID)
	if err != nil {
		return nil, nil, err
	}
	var chunks []rules.Captured[session.Chunk]
	var handles []string
	for results.Next() {
		var c session.Chunk
		var ids []string
		if queryErr := results.Scan(append(chunkFields(&c), &ids, &c.ResultRevision, &row.Metadata.UntrustedCapture)...); queryErr != nil {
			results.Close()
			return nil, nil, queryErr
		}
		if c.Kind == session.ExternalUpload {
			handles = append(handles, ids...)
		}
		chunks = append(chunks, rules.Captured[session.Chunk]{Key: string(c.Key), Start: c.CaptureStart, Value: c})
	}
	if queryErr := results.Err(); queryErr != nil {
		return nil, nil, queryErr
	}
	return chunks, handles, nil
}

func (s *Store) flush(ctx context.Context, a queue.Admitting, prior session.Session, now time.Time, writer session.ConversationWriter) (err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	stats := FlushError{Lag: prior.Revision - prior.Flushed}
	defer func() {
		if err != nil {
			stats.Err = err
			err = &stats
		}
	}()
	id := prior.ID
	if err = lockPublication(ctx, tx, prior); err != nil {
		return err
	}
	row, _, err := readSession(ctx, tx, a.Tenant(), id, true)
	if err != nil || !row.DeletedAt.IsZero() || !publishDue(now, row) {
		return err
	}
	stats.Lag = row.Revision - row.Flushed
	chunks, handles, err := publishable(ctx, tx, &row)
	if err != nil {
		return err
	}
	stats.Chunks = len(chunks)
	for _, c := range chunks {
		stats.ResultBytes += len(c.Value.Result)
	}
	row.FirstFlush = prior.FirstFlush && row.Flushed == 0
	err = writer.Flush(ctx, a, row, rules.Rebuild(chunks))
	if closed, ok := errors.AsType[session.ClosedError](err); ok {
		if err = closeSession(ctx, tx, row, closed); err != nil {
			return err
		}
		return tx.Commit(ctx)
	}
	if errors.Is(err, session.ErrDeleted) {
		if err = markSessionDeleted(ctx, tx, a.Tenant(), id); err != nil {
			return err
		}
		return tx.Commit(ctx)
	}
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `UPDATE sessions SET flushed=revision,dirty_since=NULL
		WHERE uid=$1 AND session_id=$2`, a.Tenant(), id)
	if err != nil {
		return err
	}
	offer, err := s.oweAudio(ctx, tx, row, now)
	if err != nil {
		return err
	}
	if err = tx.Commit(ctx); err != nil {
		return err
	}
	s.afterFlush(ctx, a, row, handles, offer, now)
	return nil
}

// afterFlush runs once the flush has committed: receipt candidates, then the playable-audio save it owes.
func (s *Store) afterFlush(ctx context.Context, a queue.Admitting, row session.Session, handles []string, offer bool, now time.Time) {
	if len(handles) > 0 && s.ReceiptCandidates != nil {
		s.ReceiptCandidates(ctx, a.Tenant(), handles)
	}
	if offer {
		s.Audio.OfferAudio(ctx, a, AudioTarget{UID: row.UID, ID: row.ID, Revision: row.Revision, Published: now})
	}
}

type emptyDiscarder interface {
	DiscardEmpty(context.Context, queue.Admitting, session.Session) error
}

// discardEmpty removes a processing placeholder after all chunks finish
// without text. A real deletion remains a separate admission tombstone.
func (s *Store) discardEmpty(ctx context.Context, a queue.Admitting, id string, writer session.ConversationWriter) (err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	// Lock before reading. A read that waited for a joining chunk would still see
	// the chunks from before it, and close the session over that chunk.
	if _, err = tx.Exec(ctx, "SELECT FROM sessions WHERE uid=$1 AND session_id=$2 FOR NO KEY UPDATE", a.Tenant(), id); err != nil {
		return err
	}
	row, _, err := readSession(ctx, tx, a.Tenant(), id, true)
	if err != nil || !row.DrainedEmpty || !row.DeletedAt.IsZero() || row.Empty {
		return err
	}
	if row.ConversationID != "" {
		discard, ok := writer.(emptyDiscarder)
		if !ok {
			return session.ErrInvalid
		}
		err = discard.DiscardEmpty(ctx, a, row)
		if errors.Is(err, session.ErrDeleted) {
			if err = markSessionDeleted(ctx, tx, row.UID, id); err != nil {
				return err
			}
			return tx.Commit(ctx)
		}
		if err != nil {
			return err
		}
	}
	_, err = tx.Exec(ctx, "UPDATE sessions SET empty_at=clock_timestamp(),conversation_id=NULL WHERE uid=$1 AND session_id=$2", row.UID, id)
	if err != nil {
		return err
	}
	return tx.Commit(ctx)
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
