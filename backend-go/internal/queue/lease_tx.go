package queue

import (
	"context"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"
)

// LeaseIdentity is a copy of the job and claim identifiers issued together.
type LeaseIdentity struct {
	Tenant  string
	JobKey  string
	Token   int64
	Attempt int
}

// LeaseIdentity returns the identifiers of the claim that issued this guard.
// Call Err to check guard lifetime and VerifyLeaseTx to fence a database write.
func (g Guarded) LeaseIdentity() LeaseIdentity {
	return LeaseIdentity{Tenant: g.lease.tenant, JobKey: g.lease.key, Token: g.lease.token, Attempt: g.attempt}
}

// LeaseLostError means the identified claim was no longer live at verification.
type LeaseLostError struct{}

func (LeaseLostError) Error() string { return ErrLease.Error() }
func (LeaseLostError) Unwrap() error { return ErrLease }

// VerifyLeaseTx verifies the exact claim before the caller writes in tx. The row
// remains share-locked until the transaction ends, so a reclaim or settlement
// cannot change that claim before the caller commits. The caller is responsible
// for taking any tenant or subject barriers required by its write.
func (s *Store) VerifyLeaseTx(ctx context.Context, tx pgx.Tx, id LeaseIdentity) error {
	// Check expiry after locking. A wait behind a row writer may outlast the lease
	// even when that writer does not change the row.
	const query = `WITH held AS MATERIALIZED (
 SELECT lease_until FROM queue_jobs
 WHERE job_key=$1 AND uid=$2 AND lease_token=$3 AND attempts=$4 AND state='leased'
 FOR SHARE
)
SELECT 1 FROM held WHERE lease_until > clock_timestamp()`
	var live int
	err := tx.QueryRow(ctx, query, id.JobKey, id.Tenant, id.Token, id.Attempt).Scan(&live)
	if errors.Is(err, pgx.ErrNoRows) {
		return LeaseLostError{}
	}
	if err != nil {
		return fmt.Errorf("verify transaction lease: %w", err)
	}
	return nil
}
