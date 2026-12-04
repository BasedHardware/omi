package queue

import (
	"context"
	"errors"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

func guardedLease(t *testing.T, ctx context.Context, r *Run) LeaseIdentity {
	t.Helper()
	var id LeaseIdentity
	if err := r.Guard(ctx, func(_ context.Context, g Guarded) error {
		id = g.LeaseIdentity()
		return g.Err()
	}); err != nil {
		t.Fatal(err)
	}
	token, attempt := r.LeaseIdentity()
	if id != (LeaseIdentity{Tenant: r.job.Tenant, JobKey: r.job.Key, Token: token, Attempt: attempt}) {
		t.Fatalf("guard identity %+v disagrees with the issuing claim", id)
	}
	return id
}

func assertLeaseLost(t *testing.T, err error) {
	t.Helper()
	if _, typed := errors.AsType[LeaseLostError](err); !typed || !errors.Is(err, ErrLease) {
		t.Fatalf("expected typed lease loss, got %v", err)
	}
}

func TestVerifyLeaseTxRejectsLostClaim(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	job := enqueue(t, ctx, s, demo("job", "tenant"))
	first := claim(t, ctx, s)
	id := guardedLease(t, ctx, first)
	verify := func(id LeaseIdentity) error {
		return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error { return s.VerifyLeaseTx(ctx, tx, id) })
	}
	if err := verify(id); err != nil {
		t.Fatalf("verify live lease: %v", err)
	}
	mismatched := id
	mismatched.Attempt++
	assertLeaseLost(t, verify(mismatched))
	due(t, ctx, s, job.Key)
	assertLeaseLost(t, verify(id))
	second := claim(t, ctx, s)
	assertLeaseLost(t, verify(id))
	current := guardedLease(t, ctx, second)
	if err := verify(current); err != nil {
		t.Fatalf("verify replacement lease: %v", err)
	}
	apply(t, second, Done())
	assertLeaseLost(t, verify(current))
}

func TestVerifyLeaseTxExcludesReclaim(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "tenant"))
	first := claim(t, ctx, s)
	id := guardedLease(t, ctx, first)
	// The real claim path can consider this row immediately but the lease remains
	// live long enough to verify. Force the competing claim to wait for wall expiry.
	if _, err := s.pool.Exec(ctx, `UPDATE queue_jobs SET lease_until=clock_timestamp()+interval '2 seconds',
ready_at=clock_timestamp() WHERE job_key=$1`, id.JobKey); err != nil {
		t.Fatal(err)
	}
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.VerifyLeaseTx(ctx, tx, id); err != nil {
			return err
		}
		eventually(t, ctx, "lease expires while caller's row lock is held", func() bool {
			var expired bool
			err := s.pool.QueryRow(ctx, "SELECT lease_until<=clock_timestamp() FROM queue_jobs WHERE job_key=$1", id.JobKey).
				Scan(&expired)
			if err != nil {
				t.Fatal(err)
			}
			return expired
		})
		if _, err := tryClaim(ctx, s); !errors.Is(err, ErrAbsent) {
			t.Fatalf("reclaim did not skip the caller's locked row: %v", err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if next := claim(t, ctx, s); next.job.Token == id.Token || next.job.Attempts != id.Attempt+1 {
		t.Fatalf("expected a new claim after caller commit: %+v", next.job)
	}
}

func TestVerifyLeaseTxChecksExpiryAfterLock(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "tenant"))
	id := guardedLease(t, ctx, claim(t, ctx, s))
	// Hold a conflicting lock without changing the row. The lease must expire
	// before the verifier can read it under FOR SHARE.
	if _, err := s.pool.Exec(ctx, "UPDATE queue_jobs SET lease_until=clock_timestamp()+interval '2 seconds' WHERE job_key=$1", id.JobKey); err != nil {
		t.Fatal(err)
	}
	verified := make(chan error, 1)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT job_key FROM queue_jobs WHERE job_key=$1 FOR NO KEY UPDATE", id.JobKey); err != nil {
			return err
		}
		go func() {
			verified <- pg.InTx(ctx, s.pool, func(peer pgx.Tx) error {
				return s.VerifyLeaseTx(ctx, peer, id)
			})
		}()
		waitForBlockedClient(t, ctx, s, tx)
		_, err := tx.Exec(ctx, `SELECT pg_sleep(greatest(0,extract(epoch FROM lease_until-clock_timestamp())))
FROM queue_jobs WHERE job_key=$1`, id.JobKey)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	assertLeaseLost(t, <-verified)
}
