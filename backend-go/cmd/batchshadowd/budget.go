package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

const migrateBudgetSQL = `
CREATE TABLE IF NOT EXISTS batch_shadow_read_budget (
    minute timestamptz PRIMARY KEY,
    reads bigint NOT NULL CHECK (reads >= 0)
)`

const budgetTotalsSQL = `
SELECT COALESCE(sum(reads) FILTER (WHERE minute >= $2), 0)::bigint,
       COALESCE(sum(reads) FILTER (WHERE minute >= $1), 0)::bigint
FROM batch_shadow_read_budget
WHERE minute >= least($1, $2)`

var errReadBudget = errors.New("shadow Firestore read budget stopped")

type budgetStopError struct{ delay time.Duration }

func (*budgetStopError) Error() string { return errReadBudget.Error() }
func (*budgetStopError) Unwrap() error { return errReadBudget }

// The ledger survives leader changes. Keep the preceding 60 UTC minute buckets, including
// the oldest partial minute, to enforce a conservative rolling one-hour cap.
type readBudget struct {
	pool      *pgxpool.Pool
	clock     clock.Clock
	hour, day int
	metrics   *metrics
}

type budgetQuery interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

func (b *readBudget) capacity(ctx context.Context, query budgetQuery, minute time.Time) (remaining int, retry time.Duration, err error) {
	var hour, day int64
	dayStart := minute.Truncate(24 * time.Hour)
	if err := query.QueryRow(ctx, budgetTotalsSQL, dayStart, minute.Add(-time.Hour)).Scan(&hour, &day); err != nil {
		return 0, 0, err
	}
	hourRemaining, dayRemaining := int64(b.hour)-hour, int64(b.day)-day
	if dayRemaining <= hourRemaining {
		return int(max(0, dayRemaining)), dayStart.Add(24 * time.Hour).Sub(minute), nil
	}
	return int(max(0, hourRemaining)), time.Minute, nil
}

func (b *readBudget) fits(ctx context.Context, query budgetQuery, minute time.Time, n int) error {
	remaining, retry, err := b.capacity(ctx, query, minute)
	if err != nil {
		return err
	}
	if n > remaining {
		b.metrics.budgetStopped.Inc()
		return &budgetStopError{delay: retry}
	}
	return nil
}

func (b *readBudget) available(ctx context.Context) error {
	return b.fits(ctx, b.pool, b.minute(), 1)
}

func (b *readBudget) minute() time.Time { return b.clock.Now().UTC().Truncate(time.Minute) }

// passBudget gives both family passes the same estimate of available capacity. The
// Reader independently reserves the actual calls so concurrent workers cannot overspend.
type passBudget struct{ remaining int }

func (b *passBudget) Take(reads int) bool {
	if reads < 1 || reads > b.remaining {
		return false
	}
	b.remaining -= reads
	return true
}

// reserve commits the full worst-case charge before the RPC. An interrupted read or a
// failed refund leaves that charge in place. The table lock serializes reservations
// even if a dead leader's cancellation overlaps a replacement leader.
func (b *readBudget) reserve(ctx context.Context, n int) (time.Time, error) {
	if n < 1 {
		return time.Time{}, errors.New("invalid Firestore read reservation")
	}
	var minute time.Time
	err := pg.InTx(ctx, b.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "LOCK TABLE batch_shadow_read_budget IN SHARE ROW EXCLUSIVE MODE"); err != nil {
			return err
		}
		minute = b.minute()
		if err := b.fits(ctx, tx, minute, n); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `INSERT INTO batch_shadow_read_budget (minute, reads)
VALUES ($1,$2) ON CONFLICT (minute) DO UPDATE SET reads = batch_shadow_read_budget.reads + excluded.reads`, minute, int64(n))
		return err
	})
	return minute, err
}

func (b *readBudget) refund(ctx context.Context, minute time.Time, n int) error {
	if n <= 0 {
		return nil
	}
	_, err := b.pool.Exec(ctx, "UPDATE batch_shadow_read_budget SET reads = reads - $2 WHERE minute = $1", minute, int64(n))
	return err
}

func (b *readBudget) purge(ctx context.Context) error {
	_, err := b.pool.Exec(ctx, "DELETE FROM batch_shadow_read_budget WHERE minute < $1", b.clock.Now().UTC().Add(-48*time.Hour))
	return err
}
