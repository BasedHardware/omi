// batchshadowd records a read-only comparison of Go and Python batch work.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pythonbatch"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/shadowsink"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	causeGateAbandoned queue.Cause = "gate_abandoned"
	causeBudgetStopped queue.Cause = "budget_stopped"
	causeOutsideCohort queue.Cause = "outside_cohort"
)

func main() {
	if err := command(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func command(args []string) error {
	if len(args) != 1 || (args[0] != "migrate" && args[0] != "serve" && args[0] != "report") {
		return errors.New("usage: batchshadowd migrate|serve|report")
	}
	cfg, err := readConfig(os.LookupEnv, os.Environ(), args[0] == "serve")
	if err != nil {
		return err
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	return run(ctx, args[0], cfg, os.Stdout, newMetrics())
}

func queuePolicy() queue.Config {
	return queue.Config{
		Workers: 4, Lease: time.Minute, Backoff: time.Second, BudgetDelay: 45 * time.Minute,
		GateTimeout: 14 * 24 * time.Hour, GateAbandoned: causeGateAbandoned,
		MaxAttempts: 5, DeterministicMax: 4, ReconcileMax: 20,
	}
}

func shadowKinds() []queue.Kind {
	causes := append([]queue.Cause{causeBudgetStopped, causeOutsideCohort}, pythonbatch.Causes()...)
	causes = append(causes, shadowsink.Causes()...)
	return []queue.Kind{batchunit.Declaration(causes...)}
}

func openPool(ctx context.Context, database string, m *metrics) (*pgxpool.Pool, error) {
	cfg, err := pgxpool.ParseConfig(database)
	if err != nil {
		return nil, errors.New("invalid shadow database pool configuration")
	}
	cfg.ConnConfig.Tracer = m
	cfg.ConnConfig.RuntimeParams["statement_timeout"] = "15000"
	cfg.ConnConfig.RuntimeParams["lock_timeout"] = "12000"
	cfg.MaxConns = 8
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, errors.New("shadow database pool failed")
	}
	return pool, nil
}

func run(ctx context.Context, action string, cfg config, out io.Writer, m *metrics) error {
	database := shadowDatabase
	if cfg.testDatabase != "" {
		database = cfg.testDatabase
	}
	if !databaseURLMatches(cfg.databaseURL, database) {
		return errors.New("invalid shadow database target")
	}
	startup, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	pool, err := openPool(startup, cfg.databaseURL, m)
	if err != nil {
		return err
	}
	defer pool.Close()
	c := clock.System{}
	sink := shadowsink.New(pool, c)
	if action == "report" {
		return writeReport(startup, out, sink)
	}

	m.postgresCall()
	store, err := queue.Open(startup, cfg.databaseURL, queuePolicy(), shadowKinds(), nil, c)
	if err != nil {
		return errors.New("queue database connection failed")
	}
	defer store.Close()
	if action == "migrate" {
		m.postgresCall()
		if err := store.Migrate(startup); err != nil {
			return errors.New("queue database migration failed")
		}
		if err := sink.Migrate(startup); err != nil {
			return errors.New("shadow sink migration failed")
		}
		if _, err := pool.Exec(startup, migrateBudgetSQL+markShadowDatabaseSQL); err != nil {
			return errors.New("shadow read budget migration failed")
		}
		return nil
	}
	return serve(ctx, startup, cfg, store, sink, pool, c, m)
}
