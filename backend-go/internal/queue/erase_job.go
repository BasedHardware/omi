package queue

import (
	"context"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// EraseJob waits out this job's guard and removes the job and its receipts.
// It leaves a salted tombstone so the same tenant cannot enqueue the key again.
func (sc *Scope) EraseJob(ctx context.Context, key string) error {
	if sc.open == nil || !sc.open.Load() || key == "" {
		return ErrState
	}
	tenant := sc.tenant
	err := pgx.BeginFunc(ctx, sc.conn, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,"+jobLockSeed+"))", key); err != nil {
			return fmt.Errorf("lock job for erasure: %w", err)
		}
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,447122))", key); err != nil {
			return fmt.Errorf("fence admissions for erasure: %w", err)
		}
		_, err := tx.Exec(ctx, `WITH erased AS (DELETE FROM queue_jobs WHERE uid=$1 AND job_key=$2)
INSERT INTO queue_job_erasure(key_hash) VALUES (queue_erased_job_hash($1,$2)) ON CONFLICT DO NOTHING`, tenant, key)
		if err != nil {
			return fmt.Errorf("erase job: %w", err)
		}
		return nil
	})
	if err == nil {
		sc.store.signal()
	}
	return err
}

func (sc *Scope) checkErasedKey(ctx context.Context, key string) error {
	var erased bool
	err := sc.conn.QueryRow(ctx, `SELECT EXISTS
(SELECT FROM queue_job_erasure WHERE key_hash=queue_erased_job_hash($1,$2))`, sc.tenant, key).Scan(&erased)
	if err != nil {
		return fmt.Errorf("read job tombstone: %w", err)
	}
	if erased {
		return ErrErased
	}
	return nil
}

// checkJobAdmission holds the key through the transaction and checks its tombstone.
// The insert trigger also calls it, including for binaries that predate EraseJob.
func checkJobAdmission(ctx context.Context, tx pgx.Tx, tenant, key string) error {
	_, err := tx.Exec(ctx, "SELECT queue_check_job_admission($1,$2)", tenant, key)
	return jobAdmissionError(err)
}

func jobAdmissionError(err error) error {
	if db, ok := errors.AsType[*pgconn.PgError](err); ok && db.Code == "P0Q01" {
		return ErrErased
	}
	return err
}
