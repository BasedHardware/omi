package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
		var target string
		err := tx.QueryRow(ctx, `SELECT target_conversation_id FROM sessions s
   WHERE uid=$1 AND session_id=$2 AND kind='native_record'
   AND NOT EXISTS (SELECT FROM session_record_retention r WHERE `+recordingKey+`)`, a.Tenant(), c.SessionID).Scan(&target)
		if errors.Is(err, pgx.ErrNoRows) {
			continue
		}
		if err != nil {
			return err
		}
		if s.NativeDocs == nil {
			return queue.ErrState
		}
		var row map[string]any
		if err = s.NativeDocs.ReadTenant(ctx, a, func(read docstore.TenantReadTx) error {
			found, e := read.Get([]string{"conversations", target}, &row)
			if e == nil && (!found || row["deleted"] == true) {
				return session.ErrDeleted
			}
			return e
		}); err != nil {
			return err
		}
		if _, err = tx.Exec(ctx, `INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,$2,$3)`, a.Tenant(), target, session.RetainedCapture(row)); err != nil {
			return err
		}
	}
	return nil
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

// Both upload admission and first-time retention take the tenant lock.
func (s *Store) lockAdmission(ctx context.Context, tx pgx.Tx, uid string) error {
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
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)`, uid).Scan(&refused); err != nil {
		return err
	}
	if refused {
		return queue.ErrErased
	}
	return nil
}
