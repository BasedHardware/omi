package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	secondError      = "(c.kind='external_upload' AND c.route IN ('modulate','soniox') AND c.metadata->>'vendor_resend'='error')"
	finalTry         = "COALESCE(c.metadata->>'vendor_resend'='" + session.ResendFinal + "',false)"
	secondErrorLimit = 10 * 3600
	dueErrors        = `SELECT uid,chunk_key FROM session_chunks WHERE state='failed' AND metadata ? 'second_error_due'
 AND ready_at<=statement_timestamp() ORDER BY ready_at LIMIT 32`
)

// RetrySecondErrors runs on the leader connection. A failed piece does not
// hold the session open while it waits. Retire refusals, rotate unknown reads,
// ask again hourly while no finished conversation surrounds the piece, and leave
// over-budget audio due. The staged copy's end stops all of them.
func (s *Store) RetrySecondErrors(ctx context.Context, conn *pgx.Conn) error {
	if !s.SecondError {
		return nil
	}
	rows, err := conn.Query(ctx, dueErrors)
	if err != nil {
		return err
	}
	type key struct{ UID, Key string }
	pieces, err := pgx.CollectRows(rows, pgx.RowToStructByPos[key])
	if err != nil {
		return err
	}
	var used float64
	if len(pieces) > 0 {
		if err := conn.QueryRow(ctx, usedSecondsSQL).Scan(&used); err != nil {
			return err
		}
	}
	for _, k := range pieces {
		if used >= secondErrorLimit {
			break
		}
		p := RecoveryPiece{UID: k.UID, Key: k.Key, extra: true}
		outcome, err := s.Recover(ctx, conn, &p, true)
		if err != nil {
			return err
		}
		if outcome == RecoverySent {
			used += p.Seconds
			continue
		}
		wait := time.Duration(0)
		if outcome == RecoveryUnknown {
			wait = time.Minute
		}
		if outcome == RecoveryRecording {
			wait = time.Hour
		}
		_, err = conn.Exec(ctx, `UPDATE session_chunks SET
 metadata=CASE WHEN $3 THEN metadata ELSE metadata-'second_error_due' END,
 ready_at=CASE WHEN $3 THEN statement_timestamp()+$4::interval ELSE ready_at END
 WHERE uid=$1 AND chunk_key=$2 AND state='failed' AND metadata ? 'second_error_due' AND ready_at<=statement_timestamp()`,
			k.UID, k.Key, wait > 0, wait)
		if err != nil {
			return err
		}
	}
	return nil
}

const usedSecondsSQL = `SELECT COALESCE(sum(seconds),0) FROM session_second_error_budget
 WHERE opened_at>statement_timestamp()-interval '24 hours'`

// The anonymous debit survives erasure of the chunk. Serialize before the
// sum so even concurrent callers read the last committed debit. The debit,
// final mark and retake all roll back if reopening loses the row.
const budgetSQL = `INSERT INTO session_second_error_budget (opened_at,seconds)
 SELECT statement_timestamp(),$1::float8
 WHERE (` + usedSecondsSQL + `)+$1::float8 <= $2`

var errNoReopen = errors.New("piece unavailable or over budget")

func reserveFinal(ctx context.Context, tx pgx.Tx, seconds float64) error {
	if _, err := tx.Exec(ctx, "LOCK TABLE session_second_error_budget IN EXCLUSIVE MODE"); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "DELETE FROM session_second_error_budget WHERE opened_at<=statement_timestamp()-interval '24 hours'"); err != nil {
		return err
	}
	tag, err := tx.Exec(ctx, budgetSQL, seconds, secondErrorLimit)
	if err == nil && tag.RowsAffected() == 0 {
		return errNoReopen
	}
	return err
}

var errFinalRefused = errors.New("final send no longer allowed")

const checkFinalSQL = `SELECT s.conversation_id,c.capture_start_s,c.capture_end_s
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND c.chunk_key=$2 AND c.state='reserved' AND c.lease_until>statement_timestamp()
 AND ` + finalTry + ` AND NOT ` + keepNoAudio + ` AND ` + recoveryFences + ` AND ` + addsNothingNew

// Repeat the live policy and binding checks after staging and at each Soniox
// POST. An unavailable authority cannot authorize this last send.
func (s *Store) checkFinal(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) error {
	if !s.SecondError {
		return errFinalRefused
	}
	p := RecoveryPiece{UID: a.Tenant(), Key: string(key), extra: true}
	err := s.pool.QueryRow(ctx, checkFinalSQL, p.UID, key).Scan(&p.conversation, &p.start, &p.end)
	if errors.Is(err, pgx.ErrNoRows) {
		return errFinalRefused
	}
	if err != nil {
		return err
	}
	seen, err := s.ownerSees(ctx, a, &p)
	if errors.Is(err, docstore.ErrOwnerDeleting) || err == nil && seen != RecoverySendable {
		return errFinalRefused
	}
	return err
}

// RegisterFinalTry counts grants and terminal transitions, never claim polls.
func (s *Store) RegisterFinalTry(reg *prometheus.Registry) {
	reached := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_go_batch_extra_try_total", Help: "Pieces granted a final send after two vendor errors."})
	outcomes := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_extra_try_outcomes_total", Help: "Outcomes of final vendor tries after two errors."}, []string{"outcome"})
	for _, v := range []string{"words", "no_words", "failed_again", "before_grant"} {
		outcomes.WithLabelValues(v)
	}
	reg.MustRegister(reached, outcomes)
	s.observeFinal = func(outcome string, n int) {
		if outcome == "granted" {
			reached.Add(float64(n))
			return
		}
		outcomes.WithLabelValues(outcome).Add(float64(n))
	}
}

func (s *Store) finalOutcome(outcome string, n int) {
	if s.observeFinal != nil {
		s.observeFinal(outcome, n)
	}
}

// Owner retries have an independent rolling 24-hour limit across all replicas.
func reserveOwner(ctx context.Context, tx pgx.Tx, seconds, limit float64) error {
	if _, err := tx.Exec(ctx, "LOCK TABLE recording_retry_budget IN EXCLUSIVE MODE"); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "DELETE FROM recording_retry_budget WHERE opened_at<=statement_timestamp()-interval '24 hours'"); err != nil {
		return err
	}
	tag, err := tx.Exec(ctx, `INSERT INTO recording_retry_budget(seconds) SELECT $1::float8 WHERE (SELECT COALESCE(sum(seconds),0) FROM recording_retry_budget)+$1 <= $2`, seconds, limit)
	if err == nil && tag.RowsAffected() == 0 {
		return ErrRetryCap
	}
	return err
}
