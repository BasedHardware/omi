package sessionstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// Close belongs to the first eligible Finish or idle interval, never to
// the later poll, retry or delivery. PostgreSQL LEAST ignores a NULL Finish.
const summaryClose = `LEAST(s.finished_at,s.last_chunk_at + interval '10 minutes')`

// A new chunk or replacement Finish can beat the first poll. Read the old
// row in the same statement that moves its clock, before inserting the chunk.
// Finish binds the revision at $6. Chunk admission moves it to $10.
const keepOriginalClose = `
 (summary_obligated_at,summary_obligated_rev) = (
    SELECT CASE WHEN due THEN ` + summaryClose + ` ELSE s.summary_obligated_at END,
           CASE WHEN due THEN $6 ELSE s.summary_obligated_rev END
    FROM (SELECT CASE WHEN $6::text<>'' AND s.summary_obligated_at IS NULL
      AND s.summary_disposition IS DISTINCT FROM 'reopened'
      AND s.deleted_at IS NULL AND s.conversation_id IS NOT NULL AND s.summary_at IS NULL
      AND s.revision=s.flushed AND s.revision>0 AND ` + summaryClose + `<=statement_timestamp()
      THEN ` + noActiveChunks + ` AND ` + recordEligible + ` ELSE false END AS due) eligibility),`

// Commit independently before enqueue: the task can outlive a rollback
// of the dispatch receipt. The locked dispatch still rechecks eligibility.
func (s *Store) stampObligation(ctx context.Context, target SummaryTarget, now time.Time) error {
	if s.SummaryRevision == "" {
		return nil
	}
	_, err := s.pool.Exec(ctx, `UPDATE sessions s SET summary_obligated_at=`+summaryClose+`,
		summary_obligated_rev=$5 WHERE s.uid=$3 AND s.session_id=$4
		AND s.summary_obligated_at IS NULL AND s.summary_disposition IS DISTINCT FROM 'reopened'
		AND `+summaryEligible+` AND s.revision=$6 AND
        (s.kind<>'native_record' OR EXISTS (`+openRecording+` AND r.generation=$7))`,
		now.Add(-rules.SummaryIdle), now, target.UID, target.ID, s.SummaryRevision, target.Revision, target.Generation)
	return err
}

// RecordSummaryDelivery receives only a committed first usable summary. A
// callback can race dispatch commit, so summary_at is not a prerequisite.
func (s *Store) RecordSummaryDelivery(ctx context.Context, a queue.Admitting, id, conversation string, at time.Time) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	if s.SummaryRevision == "" {
		return false, nil
	}
	tag, err := s.pool.Exec(ctx, `UPDATE sessions SET summary_delivered_at=$4
		WHERE uid=$1 AND session_id=$2 AND conversation_id=$3 AND deleted_at IS NULL
		AND summary_obligated_at <= $4 AND $4 <= clock_timestamp() AND summary_delivered_at IS NULL`,
		a.Tenant(), id, conversation, at)
	return tag.RowsAffected() == 1, err
}
