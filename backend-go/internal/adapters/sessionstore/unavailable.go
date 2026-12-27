package sessionstore

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// UnavailableWriter reserves one bounded inspection, then verifies the reservation
// against the same seal and request before making the temporary status visible.
type UnavailableWriter interface {
	CheckUnavailable(context.Context, queue.Admitting, session.Session, time.Time, int64) (int64, error)
}

// FinishTarget identifies the session and original recording awaiting Finish.
type FinishTarget struct{ UID, ID, Conversation string }

type finishCopy struct {
	sessionID string
	key       session.IdempotencyKey
	object    session.ObjectRef
	settled   time.Time
	revision  int64
	unknown   bool
}

var errFinishTooLarge = errors.New("recording exceeds finish inspection limit")
var errFinishChanged = errors.New("recording changed during copy check")

// ReportUnavailable never updates a chunk, releases custody or settles a lease.
// No SQL lock spans an object lookup. A second snapshot fences a concurrent
// upload, late result, privacy change or replacement of any part of the recording.
func (s *Store) ReportUnavailable(ctx context.Context, a queue.Admitting, target FinishTarget, now time.Time, w UnavailableWriter, copies CopyLookup) (outcome string, reportErr error) {
	if err := a.Err(); err != nil {
		return "", err
	}
	if target.UID != a.Tenant() || target.Conversation == "" || copies == nil {
		return "", session.ErrInvalid
	}
	var before []finishCopy
	var attempt int64
	defer func() {
		outcome, reportErr = finishOutcome(outcome, reportErr, attempt)
	}()
	err := s.inspectRecording(ctx, a, target, now, func(permit queue.Admitting, row session.Session, parts []finishCopy) error {
		before = parts
		var err error
		attempt, err = w.CheckUnavailable(ctx, permit, row, now, 0)
		return err
	})
	if err != nil || attempt == 0 {
		return "", err
	}
	var chunks []session.Chunk
	for _, p := range before {
		if p.object.URI != "" {
			chunks = append(chunks, session.Chunk{UID: target.UID, Key: p.key, Object: p.object})
		}
	}
	present, err := copies.Stored(ctx, a, chunks)
	if err != nil {
		return "", err
	}
	if len(present) != len(chunks) {
		return "", errFinishChanged
	}
	outcome = "copies_present"
	if len(chunks) != len(before) || slices.Contains(present, false) {
		outcome = "copy_missing"
	}
	var done bool
	err = s.inspectRecording(ctx, a, target, now, func(permit queue.Admitting, row session.Session, after []finishCopy) error {
		if !slices.Equal(before, after) {
			return errFinishChanged
		}
		confirmed, checkErr := w.CheckUnavailable(ctx, permit, row, now, attempt)
		done = confirmed == attempt
		return checkErr
	})
	if err != nil || !done {
		return "", err
	}
	return outcome, nil
}

func finishOutcome(outcome string, err error, attempt int64) (string, error) {
	var pgErr *pgconn.PgError
	switch {
	case errors.Is(err, errFinishTooLarge):
		return "too_large", queue.ErrDeferred
	case errors.As(err, &pgErr) && pgErr.Code == "55P03":
		return "busy", queue.ErrDeferred
	case errors.Is(err, errFinishChanged) || (err == nil && outcome == "" && attempt > 0):
		return "changed", queue.ErrDeferred
	case err != nil && attempt >= session.InitialFinishChecks:
		return "backoff", err
	case err != nil:
		return "error", err
	default:
		return outcome, nil
	}
}

// The owner lock stabilizes the set of sessions. Take their locks in the same
// order as intake. Never wait for a chunk while holding its session because
// a receipt may already hold the chunk and be waiting for the session.
func (s *Store) inspectRecording(ctx context.Context, a queue.Admitting, t FinishTarget, now time.Time, inspect func(queue.Admitting, session.Session, []finishCopy) error) (err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	if _, err = tx.Exec(ctx, "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='2s'"); err != nil {
		return err
	}
	if err = s.lockUpload(ctx, tx, t.UID); err != nil {
		return err
	}
	rows, err := tx.Query(ctx, `SELECT session_id FROM sessions WHERE uid=$1 AND target_conversation_id=$2
  AND target_conversation_id<>'' AND kind='native_record' AND closed_at IS NULL ORDER BY session_id LIMIT $3 FOR NO KEY UPDATE NOWAIT`, t.UID, t.Conversation, copyChecks+1)
	if err != nil {
		return err
	}
	ids, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return err
	}
	if len(ids) > copyChecks {
		return errFinishTooLarge
	}
	if !slices.Contains(ids, t.ID) {
		return nil
	}
	if err = lockPublication(ctx, tx, session.Session{UID: t.UID, ID: t.ID, Kind: session.NativeRecord}); err != nil {
		return err
	}
	row, _, err := readSession(ctx, tx, t.UID, t.ID, false)
	if err != nil || !row.Drained || row.Kind != session.NativeRecord || row.Metadata.ConversationID != t.Conversation ||
		(row.ConversationID != "" && row.ConversationID != t.Conversation) {
		return err
	}
	row.ConversationID = t.Conversation
	return inspectParts(ctx, tx, a, t, ids, row, now, inspect)
}

func inspectParts(ctx context.Context, tx pgx.Tx, a queue.Admitting, t FinishTarget, ids []string, row session.Session, now time.Time, inspect func(queue.Admitting, session.Session, []finishCopy) error) error {
	rows, err := tx.Query(ctx, finishCopiesSQL, t.UID, ids, copyChecks+1)
	if err != nil {
		return err
	}
	defer rows.Close()
	var parts []finishCopy
	var unknown bool
	for rows.Next() {
		var p finishCopy
		var eligible bool
		if err = rows.Scan(&p.sessionID, &p.key, &p.object.URI, &p.object.Generation, &p.settled, &p.revision, &p.unknown, &eligible); err != nil {
			return err
		}
		if !eligible || p.settled.IsZero() || p.settled.After(now.Add(-24*time.Hour)) {
			return nil
		}
		if p.sessionID == t.ID && p.unknown {
			unknown = true
		}
		parts = append(parts, p)
	}
	if err = rows.Err(); err != nil {
		return err
	}
	if len(parts) > copyChecks {
		return errFinishTooLarge
	}
	if !unknown {
		return nil
	}
	return inspect(a, row, parts)
}

const finishCopiesSQL = `SELECT c.session_id,c.chunk_key,COALESCE(c.object_uri,''),COALESCE(c.object_generation,0),
 COALESCE(c.settled_at,'epoch'::timestamptz),s.revision,` + retriedEmptyGPU + `,
 c.kind='native_record' AND c.state='complete' AND c.settled_at IS NOT NULL
 AND (c.result IS NOT NULL OR c.speech_seconds=0) AND s.flushed=s.revision AND s.dirty_since IS NULL
 AND s.deleted_at IS NULL AND s.closed_at IS NULL AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
 AND s.journal_generation IS NULL AND c.backfill_revision IS NULL
 AND NOT COALESCE(c.metadata ?| ` + serverHeldKeys + `,false)
 AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false) AND ` + visibleSession + `
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
 AND (p.refused OR p.deleting OR p.purge_staging OR p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0)))
 AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1))
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.session_id=ANY($2) ORDER BY c.chunk_key LIMIT $3 FOR NO KEY UPDATE OF c NOWAIT`
