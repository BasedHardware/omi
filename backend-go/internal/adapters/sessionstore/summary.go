package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

const (
	summaryBackoff = time.Minute
	// Restoration does not wake the summary poller. Bound the added wait
	// while avoiding a Firestore transaction every minute during grace.
	deletionGraceBackoff = 5 * time.Minute
	// Late words can rebuild one conversation's notes this often, and no closer together. The gap runs between late requests, not from the first notes; a run that waits for the daily limit does not move it.
	lateSummaryLimit = 5
	lateSummaryGap   = 30 * time.Minute
)

// Summarize counts the late requests that the outbox took in summary_attempts. A
// conversation has one session, so the limit is per conversation. Past it the words stay
// in the transcript only, and summary_disposition='late_capped' marks the session. While a
// request waits, summary_at is null and summary_retry_at keeps the quiet period and the gap.
const reopenSummarySQL = `UPDATE sessions s SET
	summary_disposition=CASE WHEN o.capped THEN 'late_capped' ELSE 'reopened' END,
	summary_retry_at=CASE WHEN NOT o.capped THEN
		GREATEST($3::timestamptz,s.summary_retry_at,CASE WHEN o.made>0 THEN s.summary_at+$5::interval END) END,
	summary_at=CASE WHEN o.capped THEN s.summary_at END
FROM (SELECT COALESCE(summary_attempts,0) AS made,summary_at IS NOT NULL AND COALESCE(summary_attempts,0)>=$4 AS capped
	FROM sessions WHERE uid=$1 AND session_id=$2) o
WHERE s.uid=$1 AND s.session_id=$2 AND (s.summary_at IS NOT NULL OR s.summary_disposition='reopened')
 AND (s.kind<>'native_record' OR EXISTS (SELECT FROM session_chunks c
 WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.result_revision>$6 AND ` + transcribed + `
 AND c.result->'words'->0 IS NOT NULL))`

const summaryEligible = `s.deleted_at IS NULL AND s.conversation_id IS NOT NULL AND s.summary_at IS NULL
 AND (s.summary_retry_at IS NULL OR s.summary_retry_at <= $2)
 AND s.revision=s.flushed AND s.revision>0 AND (s.last_chunk_at<=$1 OR s.finished_at IS NOT NULL)
 AND ` + noActiveChunks

// reopenSummary asks for new notes once the conversation holds words that its
// requested notes never saw. It runs with the flush, not the settlement, so words
// the conversation refused, silence and failures reopen nothing. Late audio can be
// days old, so the retry time carries the quiet period and moves with every flush.
func reopenSummary(ctx context.Context, tx pgx.Tx, row session.Session, chunks []rules.Captured[session.Chunk], now time.Time) error {
	late := func(c rules.Captured[session.Chunk]) bool {
		if c.Value.ResultRevision <= row.Flushed {
			return false
		}
		var m session.Metadata
		return json.Unmarshal(c.Value.Metadata, &m) != nil || m.VendorResend != session.ResendFinal
	}
	if (row.Kind != session.ExternalUpload && row.Kind != session.NativeRecord) || !slices.ContainsFunc(chunks, late) {
		return nil
	}
	_, err := tx.Exec(ctx, reopenSummarySQL, row.UID, row.ID, now.Add(rules.SummaryIdle), lateSummaryLimit, lateSummaryGap, row.Flushed)
	return err
}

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
	var ready, silent bool
	err = tx.QueryRow(ctx, `SELECT EXISTS(SELECT 1 FROM sessions s WHERE `+summaryEligible+
		` AND s.uid=$3 AND s.session_id=$4 AND s.revision=$5 AND
 (s.kind<>'native_record' OR EXISTS (`+openRecording+` AND r.generation=$6 FOR SHARE))),
 EXISTS(SELECT FROM sessions s WHERE s.uid=$3 AND s.session_id=$4 AND s.kind='native_record' AND NOT EXISTS (
  SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND `+transcribed+`))`,
		now.Add(-rules.SummaryIdle), now, a.Tenant(), id, target.Revision, target.Generation).Scan(&ready, &silent)
	if err != nil || !ready {
		return err
	}
	if silent {
		// Nothing to write notes from. The request still has to settle, or the session stays open and
		// holds up its epoch's seal. Words that land later reopen it.
		if _, err = tx.Exec(ctx, `UPDATE sessions SET summary_at=clock_timestamp(),summary_retry_at=NULL,summary_disposition='parked'
			WHERE uid=$1 AND session_id=$2`, a.Tenant(), id); err != nil {
			return err
		}
		return tx.Commit(ctx)
	}
	row.RetentionGeneration = target.Generation
	return s.dispatchSummary(ctx, tx, a, row, now, outbox)
}

func (s *Store) dispatchSummary(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, now time.Time, outbox session.SummaryOutbox) error {
	id := row.ID
	measure := s.SummaryRevision != "" && !row.SummaryReopened
	var err error
	disposition, dispatchErr := outbox.EnqueueSession(ctx, a, row, now)
	if errors.Is(dispatchErr, session.ErrDeleted) {
		if measure {
			if _, err = tx.Exec(ctx, `UPDATE sessions SET summary_disposition='deleted',
				summary_committed_retries=COALESCE(summary_committed_retries,0) WHERE uid=$1 AND session_id=$2`, a.Tenant(), id); err != nil {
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
	retryAt := now.Add(summaryBackoff)
	if kind, _ := row.Kind.Normalize(); kind == session.ExternalUpload && errors.Is(dispatchErr, docstore.ErrOwnerPendingDeletion) {
		retryAt = now.Add(deletionGraceBackoff)
	}
	switch {
	case measure:
		err = recordFirstDispatch(ctx, tx, a.Tenant(), id, retryAt, disposition)
	case disposition.Terminal():
		_, err = tx.Exec(ctx, `UPDATE sessions SET summary_at=clock_timestamp(), summary_retry_at=NULL,
			summary_attempts=CASE WHEN $3 THEN COALESCE(summary_attempts,0)+1 ELSE summary_attempts END
			WHERE uid=$1 AND session_id=$2`, a.Tenant(), id, row.SummaryReopened && disposition != session.SummaryParked)
	default:
		_, err = tx.Exec(ctx, `UPDATE sessions SET summary_retry_at=$3
			WHERE uid=$1 AND session_id=$2`, a.Tenant(), id, retryAt)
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

// Every first-summary attempt commits either a retry or one final disposition.
// Leave summary_attempts to the late rebuild limit, including across rollback.
func recordFirstDispatch(ctx context.Context, tx pgx.Tx, uid, id string, retryAt time.Time, disposition session.SummaryDisposition) error {
	state := "deferred"
	if disposition == session.SummaryParked {
		state = "parked"
	} else if disposition.Terminal() {
		state = "accepted"
	}
	_, err := tx.Exec(ctx, `UPDATE sessions SET
		summary_at=CASE WHEN $3 THEN clock_timestamp() END,
		summary_retry_at=CASE WHEN NOT $3 THEN $4::timestamptz END,
		summary_committed_retries=COALESCE(summary_committed_retries,0)+CASE WHEN $3 THEN 0 ELSE 1 END,
		summary_disposition=$5
		WHERE uid=$1 AND session_id=$2`, uid, id, disposition.Terminal(), retryAt, state)
	return err
}

// Bound both ends of the leading session_summary_ready key. Filtering only
// on summary_retry_at would walk the entire partial index. Cover the full
// deletionGraceBackoff plus five seconds of worker/database clock skew.
const summaryRetrySessionsSQL = `SELECT count(*) FROM sessions
	WHERE deleted_at IS NULL AND conversation_id IS NOT NULL AND summary_at IS NULL
	AND revision=flushed AND revision>0 AND summary_retry_at IS NOT NULL
	AND COALESCE(summary_retry_at,last_chunk_at)
		BETWEEN now()-interval '5 minutes' AND now()+interval '305 seconds'
	AND summary_disposition IS DISTINCT FROM 'reopened'`

// SummaryRetrySessions counts distinct sessions in active first-summary retry.
// Reopened summaries use retry_at for normal quiet time. Retries more than
// five minutes overdue are outside this activity sample.
func (s *Store) SummaryRetrySessions(ctx context.Context) (int64, error) {
	var n int64
	err := s.pool.QueryRow(ctx, summaryRetrySessionsSQL).Scan(&n)
	return n, err
}
