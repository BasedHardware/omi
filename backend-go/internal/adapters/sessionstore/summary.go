package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// SummaryOutbox enqueues a summary for a fully published conversation.
type SummaryOutbox interface {
	EnqueueSession(context.Context, queue.Admitting, session.Session, time.Time) error
}

const summaryEligible = `s.deleted_at IS NULL AND s.conversation_id IS NOT NULL AND s.summary_at IS NULL
 AND s.revision=s.flushed AND s.revision>0 AND (s.last_chunk_at<=$1 OR s.finished_at IS NOT NULL)
 AND NOT EXISTS (SELECT 1 FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
   AND c.state IN ('pending','reserved'))`

// SummaryTargets lists sessions that are ready for summary dispatch.
func (s *Store) SummaryTargets(ctx context.Context, now time.Time, limit int) ([]PublicationTarget, error) {
	rows, err := s.pool.Query(ctx, `SELECT s.uid,s.session_id FROM sessions s WHERE `+summaryEligible+
		` ORDER BY s.last_chunk_at,s.uid,s.session_id LIMIT $2`, now.Add(-rules.SummaryIdle), limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[PublicationTarget])
}

// Summarize locks the session while it verifies its current idle window and
// makes the idempotent outbox write. Concurrent intake must take the same row.
func (s *Store) Summarize(ctx context.Context, a queue.Admitting, id string, now time.Time, outbox SummaryOutbox) (err error) {
	if scopeErr := a.Err(); scopeErr != nil {
		return scopeErr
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
	var ready bool
	err = tx.QueryRow(ctx, `SELECT EXISTS(SELECT 1 FROM sessions s WHERE `+summaryEligible+
		` AND s.uid=$2 AND s.session_id=$3)`, now.Add(-rules.SummaryIdle), a.Tenant(), id).Scan(&ready)
	if err != nil || !ready {
		return err
	}
	err = outbox.EnqueueSession(ctx, a, row, now)
	if errors.Is(err, session.ErrDeleted) {
		_, writeErr := tx.Exec(ctx, `UPDATE sessions SET deleted_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$2`, a.Tenant(), id)
		if writeErr != nil {
			return writeErr
		}
		return tx.Commit(ctx)
	}
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `UPDATE sessions SET summary_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2`, a.Tenant(), id)
	if err != nil {
		return err
	}
	return tx.Commit(ctx)
}
