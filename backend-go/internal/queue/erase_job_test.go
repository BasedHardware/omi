package queue

import (
	"context"
	"errors"
	"testing"
)

func TestEraseJobWaitsForGuard(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("guarded", "tenant"))
	r := claim(t, ctx, s)
	result := make(chan error, 1)
	err := r.Guard(ctx, func(ctx context.Context, _ Guarded) error {
		go func() {
			result <- s.Tenant(ctx, r.Job().Tenant, func(sc *Scope) error {
				return sc.EraseJob(ctx, r.Job().Key)
			})
		}()
		eventually(t, ctx, "job erasure waits for the guard", func() bool {
			var blocked bool
			err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM pg_stat_activity
WHERE datname=current_database() AND query=$1 AND wait_event='advisory')`,
				"SELECT pg_advisory_xact_lock(hashtextextended($1,"+jobLockSeed+"))").Scan(&blocked)
			if err != nil {
				t.Fatal(err)
			}
			return blocked
		})
		if _, err := s.Get(ctx, r.Job().Key); err != nil {
			t.Fatalf("guarded job disappeared: %v", err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := <-result; err != nil {
		t.Fatal(err)
	}
	if err := s.SettleExternal(ctx, r.Job().Key, r.Job().Token, Done()); !errors.Is(err, ErrLease) {
		t.Fatalf("post-erasure settlement: %v", err)
	}
}

func TestEnqueueRefusesErasedKey(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	n := demo("erased", "tenant")
	err := s.Tenant(ctx, n.Tenant, func(sc *Scope) error {
		for range 2 {
			if err := sc.EraseJob(ctx, n.Key); err != nil {
				return err
			}
		}
		_, _, err := sc.Enqueue(ctx, n)
		return err
	})
	if !errors.Is(err, ErrErased) {
		t.Fatalf("erased enqueue: %v", err)
	}
	enqueue(t, ctx, s, demo("parent", n.Tenant))
	parent := leaseExternal(t, ctx, s)
	next := demo("next", n.Tenant)
	if err := s.SettleExternal(ctx, parent.Key, parent.Token, DoneThen("late", nil, next, n)); !errors.Is(err, ErrErased) {
		t.Fatalf("continuation into erased key: %v", err)
	}
	if _, err := s.Get(ctx, next.Key); !errors.Is(err, ErrAbsent) {
		t.Fatalf("successor survived rollback: %v", err)
	}
	if job, err := s.Get(ctx, parent.Key); err != nil || job.State != StateLeased {
		t.Fatalf("parent = %+v, err = %v", job, err)
	}
}

func TestEraseJobLeavesOtherJobsOfTenant(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	target := enqueue(t, ctx, s, demo("target", "tenant"))
	enqueue(t, ctx, s, demo("sibling", target.Tenant))
	err := s.Tenant(ctx, target.Tenant, func(sc *Scope) error { return sc.EraseJob(ctx, target.Key) })
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.Get(ctx, target.Key); !errors.Is(err, ErrAbsent) {
		t.Fatalf("target survived: %v", err)
	}
	if _, err := s.Get(ctx, "sibling"); err != nil {
		t.Fatalf("sibling removed: %v", err)
	}
	enqueue(t, ctx, s, demo("new", target.Tenant))
	enqueue(t, ctx, s, demo(target.Key, "other"))
}
