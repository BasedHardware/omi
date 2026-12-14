package queue

import (
	"context"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"
)

// EnqueueBatchTx admits jobs in the caller's READ COMMITTED transaction. Before calling,
// take the tenant's shared erasure barrier on tx with
// SELECT pg_try_advisory_xact_lock_shared(hashtextextended($1,447119)) and require true.
// A batch replay preserves the first admission for each key. The caller must roll back
// on error. Workers discover committed jobs on their normal schedule scan.
func (s *Store) EnqueueBatchTx(ctx context.Context, tx pgx.Tx, tenant string, jobs []NewJob) error {
	if err := requireAdmissionLock(ctx, tx, tenant); err != nil {
		return err
	}
	sc := Scope{store: s, tenant: tenant}
	for _, job := range jobs {
		if err := sc.admissible(job); err != nil {
			return err
		}
	}
	if len(jobs) == 0 {
		return nil
	}

	// Lock the owner before touching jobs so the entire batch sees one funding decision.
	if _, err := tx.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", tenant); err != nil {
		return fmt.Errorf("ensure batch queue tenant: %w", err)
	}
	if _, err := tx.Exec(ctx, "SELECT uid FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE", tenant); err != nil {
		return fmt.Errorf("lock batch queue tenant: %w", err)
	}
	for _, job := range jobs {
		if err := s.insertBatchJob(ctx, tx, job); err != nil {
			return fmt.Errorf("enqueue batch job: %w", err)
		}
	}
	return nil
}

// Postgres exposes the high and low halves of a bigint advisory lock in classid
// and objid. Check that this backend already holds the exact tenant key, then pin
// it to the transaction even if the existing lock was session-scoped.
const admissionLockSQL = `WITH key AS (SELECT ` + tenantLock + ` AS value)
SELECT CASE WHEN current_setting('transaction_isolation') = 'read committed' AND EXISTS (
 SELECT 1 FROM pg_locks
 WHERE pid=pg_backend_pid() AND locktype='advisory' AND granted AND objsubid=1
 AND classid::bigint=(key.value >> 32 & 4294967295) AND objid::bigint=(key.value & 4294967295)
) THEN pg_try_advisory_xact_lock_shared(key.value) ELSE false END FROM key`

func requireAdmissionLock(ctx context.Context, tx pgx.Tx, tenant string) error {
	var held bool
	if err := tx.QueryRow(ctx, admissionLockSQL, tenant).Scan(&held); err != nil {
		return fmt.Errorf("check batch admission lock: %w", err)
	}
	if !held {
		return fmt.Errorf("%w: batch admission requires the tenant barrier on a read committed transaction", ErrState)
	}
	// Read the tombstone in a fresh snapshot after the transaction holds the barrier.
	var erased bool
	if err := tx.QueryRow(ctx, "SELECT EXISTS (SELECT 1 FROM queue_erasure WHERE tenant_hash="+tenantHashSQL+")", tenant).Scan(&erased); err != nil {
		return fmt.Errorf("check batch admission erasure: %w", err)
	}
	if erased {
		return ErrErased
	}
	return nil
}

func (s *Store) insertBatchJob(ctx context.Context, tx pgx.Tx, n NewJob) error {
	var wait fundingWait
	if s.kinds.kinds[n.Kind].paidProcessing && !n.FundingExempt {
		// EnqueueBatchTx holds the owner row against entitlement updates.
		var held bool
		var generation int64
		if err := tx.QueryRow(ctx, `SELECT entitlement_check_at IS NOT NULL,entitlement_generation
FROM queue_tenants WHERE uid=$1`, n.Tenant).Scan(&held, &generation); err != nil {
			return err
		}
		if held {
			// A replay keeps the first admission, even without custody metadata.
			_, err := scan(tx.QueryRow(ctx, "SELECT "+columns+" FROM queue_jobs j WHERE uid=$1 AND job_key=$2", n.Tenant, n.Key))
			if err == nil {
				return nil
			}
			if !errors.Is(err, ErrAbsent) {
				return err
			}
			wait, err = s.cfg.fundingWait(n, generation)
			if err != nil {
				return err
			}
		}
	}
	_, _, err := s.insert(ctx, tx, n, wait)
	return err
}
