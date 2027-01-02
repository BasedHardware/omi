package queue

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func batchAdmission(ctx context.Context, tx pgx.Tx, tenant string) error {
	var locked bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+tenantLock+")", tenant).Scan(&locked); err != nil {
		return err
	}
	if !locked {
		return ErrDeferred
	}
	return nil
}

func enqueueBatch(t *testing.T, ctx context.Context, s *Store, tenant string, jobs ...NewJob) {
	t.Helper()
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := batchAdmission(ctx, tx, tenant); err != nil {
			return err
		}
		return s.EnqueueBatchTx(ctx, tx, tenant, jobs)
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestEnqueueBatchTxAtomic(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	if _, err := s.pool.Exec(ctx, "CREATE TABLE batch_receipts (id text PRIMARY KEY)"); err != nil {
		t.Fatal(err)
	}
	for _, rollback := range []bool{true, false} {
		key := fmt.Sprintf("batch-%t", rollback)
		stop := errors.New("caller aborted")
		err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
			if err := batchAdmission(ctx, tx, "tenant"); err != nil {
				return err
			}
			if _, err := tx.Exec(ctx, "INSERT INTO batch_receipts VALUES ($1)", key); err != nil {
				return err
			}
			if err := s.EnqueueBatchTx(ctx, tx, "tenant", []NewJob{demo(key, "tenant")}); err != nil {
				return err
			}
			assertBatchVisibility(t, ctx, s, key, false)
			if len(s.wake) != 0 || len(s.rescan) != 0 {
				t.Error("queue signaled before the caller committed")
			}
			if rollback {
				return stop
			}
			return nil
		})
		if (rollback && !errors.Is(err, stop)) || (!rollback && err != nil) {
			t.Fatalf("caller transaction: %v", err)
		}
		assertBatchVisibility(t, ctx, s, key, !rollback)
	}
}

func assertBatchVisibility(t *testing.T, ctx context.Context, s *Store, key string, want bool) {
	t.Helper()
	var receipt, job bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM batch_receipts WHERE id=$1),
EXISTS (SELECT 1 FROM queue_jobs WHERE job_key=$1)`, key).Scan(&receipt, &job)
	if err != nil || receipt != want || job != want {
		t.Fatalf("receipt visible %t, job visible %t, want both %t: %v", receipt, job, want, err)
	}
}

func TestEnqueueBatchTxRequiresTenantLock(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	job := demo("job", "tenant")
	err := s.Tenant(ctx, job.Tenant, func(*Scope) error {
		// Neither a scope on another session nor a lock for a different tenant suffices.
		return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
			if err := batchAdmission(ctx, tx, "other"); err != nil {
				return err
			}
			return s.EnqueueBatchTx(ctx, tx, job.Tenant, []NewJob{job})
		})
	})
	if !errors.Is(err, ErrState) {
		t.Fatalf("expected missing tenant barrier to be refused: %v", err)
	}
	if err = s.EraseQueue(ctx, job.Tenant); err != nil {
		t.Fatal(err)
	}
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if lockErr := batchAdmission(ctx, tx, job.Tenant); lockErr != nil {
			return lockErr
		}
		return s.EnqueueBatchTx(ctx, tx, job.Tenant, []NewJob{job})
	})
	if !errors.Is(err, ErrErased) {
		t.Fatalf("expected erased tenant to be refused under its barrier: %v", err)
	}
}

func TestEnqueueBatchTxValidatesBeforeInsert(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	valid := demo("valid", "tenant")
	undeclared := demo("undeclared", "tenant")
	undeclared.Format++
	for _, tc := range []struct {
		job NewJob
		err error
	}{
		{demo("wrong-tenant", "other"), ErrState},
		{undeclared, ErrUndeclared},
	} {
		err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
			if err := batchAdmission(ctx, tx, valid.Tenant); err != nil {
				return err
			}
			err := s.EnqueueBatchTx(ctx, tx, valid.Tenant, []NewJob{valid, tc.job})
			if !errors.Is(err, tc.err) {
				t.Fatalf("batch validation: got %v, want %v", err, tc.err)
			}
			var key string
			return tx.QueryRow(ctx, "SELECT job_key FROM queue_jobs WHERE job_key=$1", valid.Key).Scan(&key)
		})
		if !errors.Is(err, pgx.ErrNoRows) {
			t.Fatalf("valid prefix must remain uninserted: %v", err)
		}
	}
}

func TestEnqueueBatchTxRespectsLaneOrder(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	at := s.clock.Now().Add(-time.Minute)
	early := inLane(withMeta(demo("early", "tenant"), `"first"`), "lane", at)
	late := inLane(demo("late", "tenant"), "lane", at.Add(time.Nanosecond))
	enqueueBatch(t, ctx, s, "tenant", late, early)
	enqueueBatch(t, ctx, s, "tenant", withMeta(early, `"replay"`), late)
	r := claim(t, ctx, s)
	if r.job.Key != early.Key || string(r.job.Meta) != `"first"` {
		t.Fatalf("expected first admission at lane head: %+v", r.job)
	}
	if _, err := tryClaim(ctx, s); !errors.Is(err, ErrAbsent) {
		t.Fatalf("successor claimed before lane head finished: %v", err)
	}
	apply(t, r, Done())
	r = claim(t, ctx, s)
	if r.job.Key != late.Key {
		t.Fatalf("expected lane successor, got %q", r.job.Key)
	}
	apply(t, r, Done())
	if _, err := tryClaim(ctx, s); !errors.Is(err, ErrAbsent) {
		t.Fatalf("duplicate enqueue created extra work: %v", err)
	}
}

func TestEnqueueBatchTxPreservesFunding(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	kinds := append(testKinds(), Kind{Name: "paid", Formats: []int{1}, Steps: []string{"start"}, PaidProcessing: true})
	s := openStore(t, pgtest.New(t), testConfig(), kinds)
	job := inLane(demo("paid-job", "tenant"), "lane", s.clock.Now())
	job.Kind, job.AudioDuration, job.CustodyDeadline = "paid", time.Second, s.clock.Now().Add(time.Hour)
	if err := s.HoldCondition(ctx, job.Tenant, Entitlement, 1); err != nil {
		t.Fatal(err)
	}
	enqueueBatch(t, ctx, s, job.Tenant, job)
	replay := job
	replay.CustodyDeadline = time.Time{}
	enqueueBatch(t, ctx, s, job.Tenant, replay)
	got, err := s.Get(ctx, job.Key)
	if err != nil || got.State != StateWaiting || got.Ordered {
		t.Fatalf("expected held job outside its lane: %+v, %v", got, err)
	}
	if err := s.Release(ctx, job.Tenant, Entitlement, 2); err != nil {
		t.Fatal(err)
	}
	if r := claim(t, ctx, s); r.job.Key != job.Key || !r.job.Ordered {
		t.Fatalf("expected funded job back in its lane: %+v", r.job)
	}
}
