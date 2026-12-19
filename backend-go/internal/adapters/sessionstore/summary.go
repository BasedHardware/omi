package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

const summaryBackoff = time.Minute

const summaryEligible = `s.deleted_at IS NULL AND s.conversation_id IS NOT NULL AND s.summary_at IS NULL
 AND (s.summary_retry_at IS NULL OR s.summary_retry_at <= $2)
 AND s.revision=s.flushed AND s.revision>0 AND (s.last_chunk_at<=$1 OR s.finished_at IS NOT NULL)
 AND ` + noActiveChunks

// SummaryTarget binds a poll result to the revision and recording permission it saw.
type SummaryTarget struct {
	UID, ID              string
	Revision, Generation int64
}

const summaryTargetsSQL = `SELECT s.uid,s.session_id,s.revision,
 CASE WHEN s.kind='native_record' THEN (` + openRecording + `) ELSE 0 END
 FROM sessions s WHERE ` + summaryEligible + " AND " + recordEligible +
	` ORDER BY COALESCE(s.summary_retry_at,s.last_chunk_at),s.uid,s.session_id LIMIT $3`

// SummaryTargets lists sessions that are ready for summary dispatch.
func (s *Store) SummaryTargets(ctx context.Context, now time.Time, limit int) ([]SummaryTarget, error) {
	// Order retries by their new due time so even a late poll rotates the batch.
	rows, err := s.pool.Query(ctx, summaryTargetsSQL, now.Add(-rules.SummaryIdle), now, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[SummaryTarget])
}

// Summarize locks the session while it verifies its current idle window and
// makes the idempotent outbox write. Concurrent intake must take the same row.
func (s *Store) Summarize(ctx context.Context, a queue.Admitting, target SummaryTarget, now time.Time, outbox session.SummaryOutbox) (err error) {
	if scopeErr := a.Err(); scopeErr != nil {
		return scopeErr
	}
	if target.UID != a.Tenant() {
		return queue.ErrState
	}
	id := target.ID
	if err = s.stampObligation(ctx, target, now); err != nil {
		return err
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	row, _, err := readSession(ctx, tx, a.Tenant(), id, true)
	if err != nil {
		return err
	}
	// Hold the permission through enqueue and dispatch. A stale poll cannot
	// acknowledge a newer revision or consume its retry window.
	var ready bool
	err = tx.QueryRow(ctx, `SELECT EXISTS(SELECT 1 FROM sessions s WHERE `+summaryEligible+
		` AND s.uid=$3 AND s.session_id=$4 AND s.revision=$5 AND
 (s.kind<>'native_record' OR EXISTS (`+openRecording+` AND r.generation=$6 FOR SHARE)))`,
		now.Add(-rules.SummaryIdle), now, a.Tenant(), id, target.Revision, target.Generation).Scan(&ready)
	if err != nil || !ready {
		return err
	}
	row.RetentionGeneration = target.Generation
	disposition, dispatchErr := outbox.EnqueueSession(ctx, a, row, now)
	if errors.Is(dispatchErr, session.ErrDeleted) {
		if s.SummaryRevision != "" {
			if _, err = tx.Exec(ctx, `UPDATE sessions SET summary_disposition='deleted',
				summary_attempts=COALESCE(summary_attempts,0)+1 WHERE uid=$1 AND session_id=$2`, a.Tenant(), id); err != nil {
				return err
			}
		}
		if writeErr := markSessionDeleted(ctx, tx, a.Tenant(), id); writeErr != nil {
			return writeErr
		}
		return tx.Commit(ctx)
	}
	if dispatchErr != nil {
		if disposition != session.SummaryDeferred {
			return dispatchErr
		}
		// Dispatch can exhaust the poller's deadline. The tenant and session
		// locks still protect this transaction until we return.
		var cancel context.CancelFunc
		ctx, cancel = pg.Cleanup(ctx, 3*time.Second)
		defer cancel()
	}
	err = s.recordDispatch(ctx, tx, a.Tenant(), id, now, disposition)
	// Commit the retry window before surfacing a failed dispatch to the poller.
	if err == nil {
		err = tx.Commit(ctx)
	}
	if err != nil {
		return errors.Join(dispatchErr, err)
	}
	return dispatchErr
}

// Count only committed attempts and backoff writes, never a rolled-back
// marker. The existing summary_at and retry_at still own dispatch custody.
func (s *Store) recordDispatch(ctx context.Context, tx pgx.Tx, uid, id string, now time.Time, disposition session.SummaryDisposition) error {
	state := "deferred"
	if disposition == session.SummaryParked {
		state = "parked"
	} else if disposition.Terminal() {
		state = "accepted"
	}
	_, err := tx.Exec(ctx, `UPDATE sessions SET
		summary_at=CASE WHEN $3 THEN clock_timestamp() END,
		summary_retry_at=CASE WHEN NOT $3 THEN $4::timestamptz END,
		summary_attempts=CASE WHEN $5 THEN COALESCE(summary_attempts,0)+1 ELSE summary_attempts END,
		summary_committed_retries=CASE WHEN $5 THEN COALESCE(summary_committed_retries,0)+
			CASE WHEN $3 THEN 0 ELSE 1 END ELSE summary_committed_retries END,
		summary_disposition=CASE WHEN $5 THEN $6 ELSE summary_disposition END
		WHERE uid=$1 AND session_id=$2`, uid, id, disposition.Terminal(), now.Add(summaryBackoff), s.SummaryRevision != "", state)
	return err
}
