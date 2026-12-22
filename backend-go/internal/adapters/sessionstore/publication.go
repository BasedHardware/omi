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

// InitRecovery recovers a conversation target from an earlier initialization attempt.
type InitRecovery interface {
	Recover(context.Context, queue.Admitting, session.Session) (session.Conversation, error)
}

const sessionColumns = `uid,session_id,COALESCE(conversation_id,''),live,capture_start_s,capture_end_s,last_chunk_at,
dirty_since,last_result_at,revision,flushed,deleted_at,summary_at,initialize_started_at,COALESCE(protection_level,''),first_flush_started_at,conversation_version,empty_at IS NOT NULL,revision=0 AND ` + noActiveChunks + `,
kind,record_ranges,finish,finished_at,journal_generation,` + noActiveChunks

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
		&row.Kind, &ranges, &finish, &finished, &row.Metadata.JournalGeneration, &row.Drained)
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
	if row.DrainedEmpty {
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
	var target session.Conversation
	err := readSessionMetadata(ctx, s.pool, &row)
	if err != nil {
		return err
	}
	if attempted {
		recoverer, ok := writer.(InitRecovery)
		if !ok {
			return session.ErrInvalid
		}
		target, err = recoverer.Recover(ctx, a, row)
	} else {
		tag, markErr := s.pool.Exec(ctx, `UPDATE sessions SET initialize_started_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$2 AND initialize_started_at IS NULL AND deleted_at IS NULL`, a.Tenant(), row.ID)
		if markErr != nil || tag.RowsAffected() != 1 {
			return markErr
		}
		target, err = writer.Initialize(ctx, a, row)
	}
	if errors.Is(err, session.ErrDeleted) {
		uid := a.Tenant()
		return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
			return markSessionDeleted(ctx, tx, uid, row.ID)
		})
	}
	if err != nil {
		return err
	}
	if target.ID == "" {
		return session.ErrInvalid
	}
	_, err = s.pool.Exec(ctx, `UPDATE sessions SET conversation_id=$3,live=$4,protection_level=NULLIF($5,''),conversation_version=$6
		WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL`, a.Tenant(), row.ID, target.ID, target.Live, target.Protection, nonzero(target.Version))
	return err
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

func (s *Store) flush(ctx context.Context, a queue.Admitting, prior session.Session, now time.Time, writer session.ConversationWriter) (err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	id := prior.ID
	if err = lockPublication(ctx, tx, prior); err != nil {
		return err
	}
	row, _, err := readSession(ctx, tx, a.Tenant(), id, true)
	if err != nil || !row.DeletedAt.IsZero() || !publishDue(now, row) {
		return err
	}
	row.FirstFlush = prior.FirstFlush && row.Flushed == 0
	if row.Kind == session.ExternalUpload && row.Live && row.Flushed == 0 && !row.FirstFlush {
		// A previous attempt may have moved the Firestore binding and
		// lost the reply. Resolve that witness before assuming deletion.
		stop, recoverErr := recoverLiveBinding(ctx, tx, a, row, writer)
		if recoverErr != nil {
			return recoverErr
		}
		if stop {
			return tx.Commit(ctx)
		}
	}
	chunks, handles, err := publicationChunks(ctx, tx, &row)
	if err != nil {
		return err
	}
	err = writer.Flush(ctx, a, row, rules.Rebuild(chunks))
	if errors.Is(err, session.ErrRebind) {
		// Leave the revision dirty and both admission keys intact.
		// The next attempt will recover under the same SQL row lock.
		return nil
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
	if err = tx.Commit(ctx); err == nil && len(handles) > 0 && s.ReceiptCandidates != nil {
		s.ReceiptCandidates(ctx, a.Tenant(), handles)
	}
	return err
}

func publicationChunks(ctx context.Context, tx pgx.Tx, row *session.Session) ([]rules.Captured[session.Chunk], []string, error) {
	// The session interval also includes admitted chunks without a transcript result.
	results, err := tx.Query(ctx, `SELECT `+chunkColumns+`,c.upload_ids,
		EXISTS (SELECT 1 FROM session_chunks
		    WHERE uid=$1 AND session_id=$2 AND metadata @> '{"untrusted_capture": true}')
		FROM session_chunks c
		WHERE c.uid=$1 AND c.session_id=$2 AND c.state='complete' AND c.result IS NOT NULL`, row.UID, row.ID)
	if err != nil {
		return nil, nil, err
	}
	var chunks []rules.Captured[session.Chunk]
	var handles []string
	for results.Next() {
		var c session.Chunk
		var ids []string
		if queryErr := results.Scan(append(chunkFields(&c), &ids, &row.Metadata.UntrustedCapture)...); queryErr != nil {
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

func readSessionMetadata(ctx context.Context, db database, row *session.Session) error {
	var raw []byte
	if err := db.QueryRow(ctx, `SELECT metadata FROM session_chunks WHERE uid=$1 AND session_id=$2
        ORDER BY received_at,chunk_key LIMIT 1`, row.UID, row.ID).Scan(&raw); err != nil {
		return err
	}
	if len(raw) > 0 && json.Unmarshal(raw, &row.Metadata) != nil {
		return session.ErrInvalid
	}
	return nil
}

// The explicit target is an admission key, including the empty key for
// device matches. Keep it unchanged, even during recovery and deletion.
func recoverLiveBinding(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, writer session.ConversationWriter) (bool, error) {
	// Do not acknowledge a move past a queued purge of either identity.
	// Try the owner barrier because the purger may be waiting on this row.
	var locked, blocked bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", row.UID).Scan(&locked); err != nil || !locked {
		return true, err
	}
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)
        OR EXISTS (SELECT FROM session_privacy_purges WHERE uid=$1 AND conversation_id IN ($2,$3))`, row.UID, row.ID, row.ConversationID).Scan(&blocked); err != nil || blocked {
		return true, err
	}
	recoverer, ok := writer.(InitRecovery)
	if !ok {
		return false, session.ErrInvalid
	}
	if err := readSessionMetadata(ctx, tx, &row); err != nil {
		return false, err
	}
	target, err := recoverer.Recover(ctx, a, row)
	if errors.Is(err, session.ErrDeleted) {
		return true, markSessionDeleted(ctx, tx, row.UID, row.ID)
	}
	if err != nil {
		return false, err
	}
	if target.Live && target.ID == row.ConversationID {
		return false, nil
	}
	if target.Live || target.ID != row.ID {
		return false, session.ErrInvalid
	}
	_, err = tx.Exec(ctx, `UPDATE sessions SET conversation_id=session_id,live=false,conversation_version=NULL,
       protection_level=NULLIF($3,'') WHERE uid=$1 AND session_id=$2`, row.UID, row.ID, target.Protection)
	return true, err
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
