package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Selection is only a hint. Permission takes a shared row lock through commit.
// A blocked or missing row never grants permission.
const recordingKey = "r.uid=s.uid AND r.conversation_id=s.target_conversation_id"
const openRecording = "SELECT r.generation FROM session_record_retention r WHERE " + recordingKey + " AND NOT r.blocked"
const recordEligible = "(s.kind<>'native_record' OR EXISTS (" + openRecording + "))"
const recordPermission = "(s.kind<>'native_record' OR EXISTS (" + openRecording + " FOR SHARE))"

// Admission and the operator serialize on lockAdmission, even before the
// recording exists. Only the first committed admission needs a fenced read.
func (s *Store) seedRetention(ctx context.Context, tx pgx.Tx, a queue.Admitting, chunks []session.Chunk) error {
	seen := make(map[string]bool)
	for _, c := range chunks {
		if c.SessionID == "" || seen[c.SessionID] {
			continue
		}
		seen[c.SessionID] = true
		if _, err := s.seedRecording(ctx, tx, a, c.SessionID); err != nil {
			return err
		}
	}
	return nil
}

// RetentionSeed is what SeedRecording found for one recording.
type RetentionSeed int

// A seed creates an open or a blocked row, or none when one already exists.
const (
	SeedNone RetentionSeed = iota
	SeedOpen
	SeedBlocked
)

// seedRecording creates the recording's row from its conversation, read
// under the tenant fence. A missing or deleted conversation is ErrDeleted.
// The caller holds lockAdmission.
func (s *Store) seedRecording(ctx context.Context, tx pgx.Tx, a queue.Admitting, id string) (RetentionSeed, error) {
	var target string
	err := tx.QueryRow(ctx, `SELECT target_conversation_id FROM sessions s
   WHERE uid=$1 AND session_id=$2 AND kind='native_record'
   AND NOT EXISTS (SELECT FROM session_record_retention r WHERE `+recordingKey+`)`, a.Tenant(), id).Scan(&target)
	if errors.Is(err, pgx.ErrNoRows) {
		return SeedNone, nil
	}
	if err != nil {
		return SeedNone, err
	}
	if s.NativeDocs == nil {
		return SeedNone, queue.ErrState
	}
	var row map[string]any
	if err = s.NativeDocs.ReadTenant(ctx, a, func(read docstore.TenantReadTx) error {
		found, e := read.Get([]string{"conversations", target}, &row)
		if e == nil && (!found || row["deleted"] == true) {
			return session.ErrDeleted
		}
		return e
	}); err != nil {
		return SeedNone, err
	}
	blocked := session.RetainedCapture(row)
	if _, err = tx.Exec(ctx, `INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,$2,$3)`, a.Tenant(), target, blocked); err != nil {
		return SeedNone, err
	}
	if blocked {
		return SeedBlocked, nil
	}
	return SeedOpen, nil
}

// UnseededRecording names a native recording that has no retention row and
// when its last chunk arrived.
type UnseededRecording struct {
	UID, ID     string
	LastChunkAt time.Time
}

// unseededSQL lists recordings that an older worker admitted without a row
// and that some gated step still waits on. Every gate (claim, authorize,
// dispatch, publish, promote, finish, summarize, seal) conjoins
// deleted_at IS NULL with one of these four obligations. An empty session
// never binds another chunk. A fully finished recording is not listed.
// Materialize the missing rows first so a seeded recording never needs
// a chunk lookup, even when the planner prefers a correlated subplan.
const unseededSQL = `WITH missing AS MATERIALIZED (
 SELECT s.uid,s.session_id,s.last_chunk_at,
  (s.summary_at IS NULL OR s.revision<>s.flushed OR (s.finish IS NOT NULL AND s.finished_at IS NULL)) AS pending
 FROM sessions s
 WHERE s.kind='native_record' AND s.deleted_at IS NULL AND s.empty_at IS NULL
  AND ($1::timestamptz IS NULL OR (s.last_chunk_at,s.uid,s.session_id)<($1,$2,$3))
  AND NOT EXISTS (SELECT FROM session_record_retention r WHERE ` + recordingKey + `)
  AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND p.refused)
)
 SELECT s.uid,s.session_id,s.last_chunk_at FROM missing s
 WHERE s.pending OR NOT ` + noActiveChunks + `
 ORDER BY s.last_chunk_at DESC,s.uid DESC,s.session_id DESC LIMIT $4`

// UnseededRecordings lists up to limit unfinished native recordings without
// a retention row, newest first, continuing past after when it is given. It
// reads no Firestore.
func (s *Store) UnseededRecordings(ctx context.Context, after *UnseededRecording, limit int) ([]UnseededRecording, error) {
	var last *time.Time
	var uid, id string
	if after != nil {
		last, uid, id = &after.LastChunkAt, after.UID, after.ID
	}
	rows, err := s.pool.Query(ctx, unseededSQL, last, uid, id, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[UnseededRecording])
}

// SeedRecording gives a recording admitted by a worker that predates
// retention rows the row its admission would have created. It takes the
// privacy and admission locks in admission's order and refuses what the
// admission fence refuses, so a marker, purge or erasure ordered first
// wins. A concurrent seed finds the row and does nothing.
func (s *Store) SeedRecording(ctx context.Context, uid, id string) (seed RetentionSeed, err error) {
	err = s.queue.Tenant(ctx, uid, func(scope *queue.Scope) (txErr error) {
		tx, txErr := s.pool.Begin(ctx)
		if txErr != nil {
			return txErr
		}
		defer rollbackSession(ctx, tx, &txErr)
		if _, txErr = tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid); txErr != nil {
			return txErr
		}
		if txErr = s.lockAdmission(ctx, tx, uid); txErr != nil {
			return txErr
		}
		var span pg.SessionCapture
		txErr = tx.QueryRow(ctx, `SELECT capture_start_s,capture_end_s,target_conversation_id FROM sessions
   WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL`, uid, id).Scan(&span.Start, &span.End, &span.Target)
		if errors.Is(txErr, pgx.ErrNoRows) {
			return nil
		}
		if txErr != nil {
			return txErr
		}
		fenced, txErr := pg.SessionCaptureBlocked(ctx, tx, uid, []pg.SessionCapture{span}, session.CaptureGap.Seconds())
		if txErr != nil {
			return txErr
		}
		if fenced {
			return session.ErrDeleted
		}
		if seed, txErr = s.seedRecording(ctx, tx, scope.Admitting(), id); txErr != nil {
			return txErr
		}
		return tx.Commit(ctx)
	})
	if err != nil {
		seed = SeedNone
	}
	return seed, err
}

// RecordRetention orders the single version-checked marker writer against
// Finish, grants and summary delivery. A failed drain commits the block: a
// replay of the same operation may finish draining, but cannot reopen it.
func (s *Store) RecordRetention(ctx context.Context, uid, cid string, operation, version time.Time, undo bool) error {
	if operation.IsZero() || operation.Nanosecond()%1000 != 0 || version.IsZero() {
		return session.ErrInvalid
	}
	return s.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		return s.changeRetention(ctx, scope.Admitting(), cid, operation, version, undo)
	})
}

func (s *Store) changeRetention(ctx context.Context, a queue.Admitting, cid string, operation, version time.Time, undo bool) (err error) {
	uid := a.Tenant()
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	if err = s.lockAdmission(ctx, tx, uid); err != nil {
		return err
	}
	if undo {
		if err = s.undoRetention(ctx, tx, a, cid, operation, version); err != nil {
			return err
		}
		return tx.Commit(ctx)
	}
	tag, err := tx.Exec(ctx, `INSERT INTO session_record_retention AS r(uid,conversation_id,blocked,operation_at,preimage)
    VALUES ($1,$2,true,$3,$4)
    ON CONFLICT(uid,conversation_id) DO UPDATE SET blocked=true, operation_at=$3, preimage=$4,
     generation=r.generation+CASE WHEN r.blocked THEN 0 ELSE 1 END
    WHERE (NOT r.blocked AND (r.operation_at IS NULL OR r.operation_at<$3))
     OR (r.blocked AND r.operation_at=$3 AND r.preimage=$4)`, uid, cid, operation, version.UTC().Format(time.RFC3339Nano))
	if err != nil {
		return err
	}
	if tag.RowsAffected() != 1 {
		return queue.ErrState
	}
	// A grant can be used without one more RPC. A fresh statement after
	// the exclusive lock sees every grant committed by a preceding holder.
	var busy bool
	err = tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_chunks c JOIN sessions s USING(uid,session_id)
     WHERE s.uid=$1 AND s.target_conversation_id=$2 AND s.kind='native_record'
     AND ((c.state='reserved' AND c.authorized_at IS NOT NULL) OR c.retention_ambiguous))`, uid, cid).Scan(&busy)
	if err != nil {
		return err
	}
	if err = tx.Commit(ctx); err != nil {
		return err
	}
	if busy {
		return queue.ErrState
	}
	return nil
}

// CheckRetentionUndo refuses uncoordinated or superseded checkpoints
// before the operator can remove a marker from Firestore.
func (s *Store) CheckRetentionUndo(ctx context.Context, uid, cid string, operation time.Time) error {
	var ok bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_record_retention
 WHERE uid=$1 AND conversation_id=$2 AND operation_at=$3 AND blocked)`, uid, cid, operation).Scan(&ok)
	if err == nil && !ok {
		return queue.ErrState
	}
	return err
}

func (s *Store) undoRetention(ctx context.Context, tx pgx.Tx, a queue.Admitting, cid string, operation, version time.Time) error {
	var preimage string
	var blocked bool
	if err := tx.QueryRow(ctx, `SELECT preimage,blocked FROM session_record_retention
  WHERE uid=$1 AND conversation_id=$2 AND operation_at=$3 FOR UPDATE`, a.Tenant(), cid, operation).Scan(&preimage, &blocked); err != nil {
		return err
	}
	if !blocked {
		return nil
	}
	before, err := time.Parse(time.RFC3339Nano, preimage)
	if err != nil || !version.After(before) || s.NativeDocs == nil {
		return queue.ErrState
	}
	ref, err := docstore.Doc("users", a.Tenant(), "conversations", cid)
	if err != nil {
		return err
	}
	// The matching postimage makes any delayed apply CAS on the preimage fail.
	err = s.NativeDocs.FencedRead(ctx, a, a.Tenant(), func(read *docstore.Tx) error {
		var row map[string]any
		got, e := read.GetVersion(ref, &row)
		if e != nil {
			return e
		}
		if !got.Equal(version) || row["deleted"] == true || session.RetainedCapture(row) {
			return queue.ErrState
		}
		return nil
	})
	if err != nil {
		return err
	}
	if _, err = tx.Exec(ctx, `UPDATE session_record_retention SET blocked=false,generation=generation+1
  WHERE uid=$1 AND conversation_id=$2`, a.Tenant(), cid); err != nil {
		return err
	}
	// summary_at stays NULL through upload handback. Reopen its existing
	// obligation without synthesizing a Finish or resetting a terminal row.
	_, err = tx.Exec(ctx, `UPDATE sessions SET summary_retry_at=NULL WHERE uid=$1 AND target_conversation_id=$2
  AND kind='native_record' AND deleted_at IS NULL AND summary_at IS NULL`, a.Tenant(), cid)
	return err
}

// lockUpload is lockAdmission for new audio, which an owner with cloud sync off cannot add.
func (s *Store) lockUpload(ctx context.Context, tx pgx.Tx, uid string) error {
	return s.lockOwner(ctx, tx, uid, pg.SessionUploadRefusal)
}

// Both upload admission and first-time retention take the tenant lock.
func (s *Store) lockAdmission(ctx context.Context, tx pgx.Tx, uid string) error {
	return s.lockOwner(ctx, tx, uid, "refused")
}

// lockSeal lets a recording-policy refusal through, for a seal that hands the
// owner's receipts back. An account deletion or purge is still refused.
func (s *Store) lockSeal(ctx context.Context, tx pgx.Tx, uid string) error {
	return s.lockOwner(ctx, tx, uid, "refused AND NOT purge_staging")
}

func (s *Store) lockOwner(ctx context.Context, tx pgx.Tx, uid, refusal string) error {
	// The transaction also holds the erasure barrier on its own connection.
	// Losing the outer scope's connection cannot resurrect an erased owner.
	var held bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared(hashtextextended($1,447119))",
		uid).Scan(&held); err != nil {
		return err
	}
	if !held {
		return queue.ErrState
	}
	if err := s.queue.EnqueueBatchTx(ctx, tx, uid, nil); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "SELECT uid FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE", uid); err != nil {
		return err
	}
	var refused bool
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND `+refusal+`)`, uid).Scan(&refused); err != nil {
		return err
	}
	if refused {
		return queue.ErrErased
	}
	return nil
}
