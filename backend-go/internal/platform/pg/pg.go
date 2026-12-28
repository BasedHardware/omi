// Package pg holds the few Postgres helpers every package needs, so transaction and cleanup
// handling is written once.
package pg

import (
	"context"
	"errors"
	"fmt"
	"math"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// QueryTiming separates acquiring a connection from using it. Acquired is
// zero if the pool returned an error before the query could start.
type QueryTiming struct {
	Started, Acquired, Finished time.Time
	Failed                      bool
}

// MeasureQuery includes scanning and closing rows in the SQL interval.
func MeasureQuery(ctx context.Context, pool *pgxpool.Pool, query func(*pgxpool.Conn) error) (QueryTiming, error) {
	clk := clock.System{}
	timing := QueryTiming{Started: clk.Now()}
	err := pool.AcquireFunc(ctx, func(conn *pgxpool.Conn) error {
		timing.Acquired = clk.Now()
		return query(conn)
	})
	timing.Finished, timing.Failed = clk.Now(), err != nil
	return timing, err
}

// DetectDisconnects is a BeforeConnect hook for workerd's queue and session pools.
// Session advisory locks may span long vendor calls outside a transaction.
func DetectDisconnects(_ context.Context, cfg *pgx.ConnConfig) error {
	params := cfg.RuntimeParams
	params["tcp_keepalives_idle"] = "10"
	params["tcp_keepalives_interval"] = "5"
	params["tcp_keepalives_count"] = "3"
	params["client_connection_check_interval"] = "5s"
	return nil
}

// ApplyMigration bounds each lock wait and statement in a migration file.
// Use the ledger transaction so a timeout rolls back the DDL and receipt together.
func ApplyMigration(ctx context.Context, tx pgx.Tx, sql string) error {
	if _, err := tx.Exec(ctx, "SET LOCAL lock_timeout = '5s'; SET LOCAL statement_timeout = '120s'"); err != nil {
		return err
	}
	_, err := tx.Exec(ctx, sql)
	return err
}

// InTx runs fn in a transaction. It commits when fn returns nil and rolls back otherwise,
// including when fn panics. A rollback failure is joined to fn's error, never dropped.
func InTx(ctx context.Context, pool *pgxpool.Pool, fn func(pgx.Tx) error) (err error) {
	tx, err := pool.Begin(ctx)
	if err != nil {
		return fmt.Errorf("begin: %w", err)
	}
	committed := false
	// Registered before fn runs, so a panic in fn cannot return an open transaction to the pool.
	defer func() {
		if !committed {
			err = errors.Join(err, rollback(ctx, tx))
		}
	}()
	if err := fn(tx); err != nil {
		return err
	}
	if err := tx.Commit(ctx); err != nil {
		return fmt.Errorf("commit: %w", err)
	}
	committed = true
	return nil
}

// rollback must run even when the caller's context is already cancelled, so it detaches
// from cancellation and bounds itself.
func rollback(ctx context.Context, tx pgx.Tx) error {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	if err := tx.Rollback(ctx); err != nil && !errors.Is(err, pgx.ErrTxClosed) {
		return fmt.Errorf("rollback: %w", err)
	}
	return nil
}

// Cleanup returns a context for work that must finish after the caller's context is
// cancelled, such as releasing a session lock. It keeps the caller's values and has its own
// deadline.
func Cleanup(ctx context.Context, limit time.Duration) (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.WithoutCancel(ctx), limit)
}

// Int32 converts n for a pool or driver setting, saturating instead of overflowing.
func Int32(n int) int32 {
	return int32(min(max(n, math.MinInt32), math.MaxInt32))
}
