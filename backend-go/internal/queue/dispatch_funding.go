package queue

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

const fundingRetry = 5 * time.Minute

type dispatchDenial struct {
	fact     EntitlementSnapshot
	deadline time.Time
}

// DenyDispatch prevents a paid call. Eligible jobs close their durable dispatch
// schedule under the same lease that observed the denial.
func DenyDispatch(fact EntitlementSnapshot, deadline time.Time) error {
	return Classify(ErrDeferred, dispatchDenial{fact, deadline})
}

func (d dispatchDenial) apply(ctx context.Context, r *Run) error {
	cfg := r.store.cfg
	if cfg.DispatchEntitlementHold && !cfg.TimeOnlyEntitlementHold && r.job.timedGeneration == 0 &&
		d.fact.Exhausted && d.fact.Generation > 0 && !d.deadline.IsZero() {
		err := r.parkDispatch(ctx, d)
		if !errors.Is(err, ErrDeferred) {
			return err
		}
	}
	return r.wait(ctx, CauseAllowanceExhausted, fundingRetry, waitRefund)
}

func (r *Run) parkDispatch(ctx context.Context, denial dispatchDenial) error {
	err := pg.InTx(ctx, r.store.pool, func(tx pgx.Tx) error {
		var generation int64
		var exhausted bool
		err := tx.QueryRow(ctx, `SELECT entitlement_generation,entitlement_check_at IS NOT NULL
FROM queue_tenants WHERE uid=$1 FOR UPDATE`, r.lease.tenant).Scan(&generation, &exhausted)
		if err != nil {
			return err
		}
		fact := denial.fact
		if generation > fact.Generation || generation == fact.Generation && !exhausted {
			return ErrDeferred
		}
		tag, err := tx.Exec(ctx, `UPDATE queue_jobs SET state='waiting',reason=$3,ready_at=NULL,
lease_until=NULL,lane_head=false,held_order_key=order_key,order_key=NULL,
custody_deadline=$4,timed_deadline=NULL,timed_generation=0,dispatch_hold=true,
attempts=attempts-1,updated_at=clock_timestamp()
WHERE job_key=$1 AND lease_token=$2 AND state='leased' AND lease_until>clock_timestamp()
AND attempts=1 AND NOT dispatch_started AND intent IS NULL AND checkpoint='null'::jsonb AND audio_seconds>0`,
			r.lease.key, r.lease.token, CauseAllowanceExhausted, denial.deadline)
		if err != nil {
			return err
		}
		if tag.RowsAffected() == 0 {
			return ErrDeferred
		}
		_, err = tx.Exec(ctx, `UPDATE queue_tenants SET entitlement_generation=$2,
entitlement_check_at=CASE WHEN entitlement_generation<$2 THEN statement_timestamp()+interval '1 hour'
ELSE entitlement_check_at END WHERE uid=$1`, r.lease.tenant, fact.Generation)
		return err
	})
	if err != nil {
		return fmt.Errorf("park dispatch funding: %w", err)
	}
	r.store.observer.Yield(r.job.Kind, CauseAllowanceExhausted)
	r.store.signal()
	return nil
}

// BeginPaidDispatch fences the last funding observation and durably marks the
// point after which a retry must preserve the existing paid operation.
func (r *Run) BeginPaidDispatch(ctx context.Context, g Guarded, fact EntitlementSnapshot) error {
	if err := g.Err(); err != nil {
		return err
	}
	if g.lease != r.lease {
		return ErrLease
	}
	if fact.Exhausted || r.job.timedGeneration > 0 && fact.Generation <= r.job.timedGeneration {
		return Classify(ErrDeferred, Yield(CauseAllowanceExhausted, fundingRetry))
	}
	if err := r.AuthorizeTimedFunding(ctx, fact); err != nil {
		return err
	}
	tag, err := r.store.pool.Exec(ctx, `UPDATE queue_jobs j SET dispatch_started=true,updated_at=clock_timestamp()
WHERE job_key=$1 AND lease_token=$2 AND state='leased' AND lease_until>clock_timestamp()
AND NOT EXISTS (SELECT 1 FROM queue_tenants t WHERE t.uid=j.uid
AND t.entitlement_generation>=$3 AND t.entitlement_check_at IS NOT NULL)`,
		r.lease.key, r.lease.token, fact.Generation)
	if err != nil {
		return fmt.Errorf("authorize paid dispatch: %w", err)
	}
	if tag.RowsAffected() == 0 {
		return Classify(ErrDeferred, Yield(CauseAllowanceExhausted, fundingRetry))
	}
	return nil
}
