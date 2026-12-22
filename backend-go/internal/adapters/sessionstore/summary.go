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
 AND NOT EXISTS (SELECT 1 FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
   AND c.state IN ('pending','reserved'))`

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
	if disposition.Terminal() {
		_, err = tx.Exec(ctx, `UPDATE sessions SET summary_at=clock_timestamp(), summary_retry_at=NULL
			WHERE uid=$1 AND session_id=$2`, a.Tenant(), id)
	} else {
		_, err = tx.Exec(ctx, `UPDATE sessions SET summary_retry_at=$3
			WHERE uid=$1 AND session_id=$2`, a.Tenant(), id, now.Add(summaryBackoff))
	}
	// Commit the retry window before surfacing a failed dispatch to the poller.
	if err == nil {
		err = tx.Commit(ctx)
	}
	if err != nil {
		return errors.Join(dispatchErr, err)
	}
	return dispatchErr
}
