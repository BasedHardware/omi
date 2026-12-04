package queue

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// DoneThen completes the job with its final checkpoint and enqueues successors for the
// same tenant in the completing transaction. A nil checkpoint keeps the saved receipt.
func DoneThen(step string, checkpoint json.RawMessage, next ...NewJob) Outcome {
	return continuation{step: step, checkpoint: checkpoint, next: next}
}

type continuation struct {
	step       string
	checkpoint json.RawMessage
	next       []NewJob
}

func (d continuation) apply(ctx context.Context, r *Run) error {
	if !r.store.kinds.hasStep(r.job.Kind, d.step) {
		return fmt.Errorf("%w: step %q of kind %q", ErrUndeclared, d.step, r.job.Kind)
	}
	err := pg.InTx(ctx, r.store.pool, func(tx pgx.Tx) error { return d.complete(ctx, tx, r) })
	if err != nil {
		return err
	}
	r.store.observer.Outcome(r.job.Kind, TerminalSuccess, CauseNone)
	r.store.signal()
	return nil
}

func (d continuation) complete(ctx context.Context, tx pgx.Tx, r *Run) error {
	tenant := r.lease.tenant
	if err := lockContinuationTenant(ctx, tx, tenant); err != nil {
		return err
	}
	if err := d.lockSuccessors(ctx, tx, r.store, tenant); err != nil {
		return err
	}
	if err := d.finish(ctx, tx, r.lease); err != nil {
		return err
	}
	for _, n := range d.next {
		if err := r.store.insertSuccessor(ctx, tx, n); err != nil {
			return err
		}
	}
	return nil
}

func (d continuation) lockSuccessors(ctx context.Context, tx pgx.Tx, s *Store, tenant string) error {
	sc := Scope{store: s, tenant: tenant}
	keys := make([]string, 0, len(d.next))
	for _, n := range d.next {
		if err := sc.admissible(n); err != nil {
			return err
		}
		keys = append(keys, n.Key)
	}
	// Lock keys before touching the parent row so an eraser holding a successor
	// key while deleting that row cannot deadlock with this completion.
	slices.Sort(keys)
	for _, key := range slices.Compact(keys) {
		if err := checkJobAdmission(ctx, tx, tenant, key); err != nil {
			return err
		}
	}
	return nil
}

func (d continuation) finish(ctx context.Context, tx pgx.Tx, held lease) error {
	tag, err := tx.Exec(ctx, `WITH held AS MATERIALIZED (
 SELECT lease_until FROM queue_jobs WHERE job_key=$1 AND lease_token=$2 AND uid=$3 AND state='leased' FOR UPDATE
)
UPDATE queue_jobs SET state='completed',outcome='success',reason=NULL,ready_at=NULL,lease_until=NULL,
lane_head=false,intent=NULL,intent_transient=false,step=$4,checkpoint=COALESCE($5,checkpoint),updated_at=clock_timestamp()
WHERE job_key=$1 AND lease_token=$2 AND uid=$3 AND state='leased'
AND EXISTS (SELECT FROM held WHERE lease_until > clock_timestamp())`,
		held.key, held.token, held.tenant, d.step, d.checkpoint)
	if err != nil {
		return fmt.Errorf("complete job with successors: %w", err)
	}
	if tag.RowsAffected() != 1 {
		return ErrLease
	}
	return nil
}

func lockContinuationTenant(ctx context.Context, tx pgx.Tx, tenant string) error {
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+tenantLock+")", tenant); err != nil {
		return fmt.Errorf("lock continuation tenant: %w", err)
	}
	// Take the owner row before the completing row, as entitlement changes do.
	_, err := tx.Exec(ctx, "SELECT uid FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE", tenant)
	if err != nil {
		return fmt.Errorf("lock continuation owner: %w", err)
	}
	return nil
}

func (s *Store) insertSuccessor(ctx context.Context, tx pgx.Tx, n NewJob) error {
	var wait fundingWait
	if s.kinds.kinds[n.Kind].paidProcessing && !n.FundingExempt {
		var err error
		wait, err = s.successorFunding(ctx, tx, n)
		if errors.Is(err, errSuccessorExists) {
			return nil
		}
		if err != nil {
			return err
		}
	}
	_, _, err := s.insert(ctx, tx, n, wait)
	return err
}

var errSuccessorExists = errors.New("queue: successor already admitted")

func (s *Store) successorFunding(ctx context.Context, tx pgx.Tx, n NewJob) (fundingWait, error) {
	// complete already holds the owner row, including against entitlement updates.
	var held bool
	var generation int64
	err := tx.QueryRow(ctx, `SELECT entitlement_check_at IS NOT NULL,entitlement_generation
FROM queue_tenants WHERE uid=$1`, n.Tenant).Scan(&held, &generation)
	if err != nil || !held {
		return fundingWait{}, err
	}
	_, err = scan(tx.QueryRow(ctx, "SELECT "+columns+" FROM queue_jobs j WHERE uid=$1 AND job_key=$2", n.Tenant, n.Key))
	if err == nil {
		return fundingWait{}, errSuccessorExists
	}
	if !errors.Is(err, ErrAbsent) {
		return fundingWait{}, err
	}
	return s.cfg.fundingWait(n, generation)
}
