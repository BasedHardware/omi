package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/shadowsink"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestMigrateIsRepeatableAndReportOnlyReturnsAggregates(t *testing.T) {
	t.Parallel()
	cfg := disposableDatabaseConfig(t)
	m := newMetrics()
	for range 2 {
		if err := run(t.Context(), "migrate", cfg, io.Discard, m); err != nil {
			t.Fatal(err)
		}
	}
	var output bytes.Buffer
	if err := run(t.Context(), "report", cfg, &output, m); err != nil {
		t.Fatal(err)
	}
	var summary shadowsink.Summary
	decoder := json.NewDecoder(&output)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&summary); err != nil || summary.Verdicts == nil {
		t.Fatalf("report did not return an aggregate summary: %v", err)
	}
}

func TestRemovedCohortOwnersAreErasedBeforeWorkersStart(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	cfg := disposableDatabaseConfig(t)
	database := cfg.databaseURL
	m, c := newMetrics(), clock.System{}
	startup, cancelStartup := context.WithCancel(ctx)
	defer cancelStartup()
	pool, poolErr := pgxpool.NewWithConfig(ctx, cancelStartupOnCleanup(t, database, cancelStartup))
	if poolErr != nil {
		t.Fatal(poolErr)
	}
	defer pool.Close()
	store, storeErr := queue.Open(ctx, database, queuePolicy(), shadowKinds(), nil, c)
	if storeErr != nil {
		t.Fatal(storeErr)
	}
	defer store.Close()
	if err := store.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	sink := shadowsink.New(pool, c)
	if err := sink.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO queue_tenants (uid) VALUES ('retained'), ('removed')"); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO shadow_cursors (owner, cursor, updated_at) VALUES ('removed', now(), now())"); err != nil {
		t.Fatal(err)
	}
	rt := runtime{config: config{cohort: []string{"retained"}}, store: store, sink: sink, budget: &readBudget{pool: pool}, m: m}
	if err := run(ctx, "migrate", cfg, io.Discard, m); err != nil {
		t.Fatal(err)
	}
	leader, err := rt.prepare(ctx, startup)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := closeLeader(ctx, leader); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	if !errors.Is(startup.Err(), context.Canceled) {
		t.Fatal("startup context was not cancelled during cohort cleanup")
	}
	var retained, evidence, erased int
	readErr := pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM queue_tenants WHERE uid='retained'),
		(SELECT count(*) FROM shadow_cursors), (SELECT count(*) FROM queue_erasure)`).Scan(&retained, &evidence, &erased)
	if readErr != nil || retained != 1 || evidence != 0 || erased != 1 {
		t.Fatalf("retained owners=%d, stale evidence=%d, erasures=%d: %v", retained, evidence, erased, readErr)
	}
	rt.config.cohort = nil
	if eraseErr := rt.eraseRemovedOwners(ctx); eraseErr != nil {
		t.Fatal(eraseErr)
	}
	if readErr := pool.QueryRow(ctx, "SELECT count(*) FROM queue_tenants").Scan(&retained); readErr != nil || retained != 0 {
		t.Fatalf("empty cohort retained %d owners: %v", retained, readErr)
	}
}

func TestCohortReconciliationRequiresMigrationMarker(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	pool := testPool(t)
	if _, err := pool.Exec(ctx, migrateBudgetSQL+`;
		CREATE TABLE queue_tenants (uid text PRIMARY KEY);
		INSERT INTO queue_tenants (uid) VALUES ('must-keep')`); err != nil {
		t.Fatal(err)
	}
	rt := runtime{budget: &readBudget{pool: pool}}
	if err := rt.eraseRemovedOwners(ctx); err == nil {
		t.Fatal("reconciled a database without the migration marker")
	}
	var rows int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM queue_tenants").Scan(&rows); err != nil || rows != 1 {
		t.Fatalf("unmarked database has %d owners: %v", rows, err)
	}
}

func disposableDatabaseConfig(t *testing.T) config {
	t.Helper()
	database := pgtest.New(t)
	parsed, err := url.Parse(database)
	if err != nil {
		t.Fatal(err)
	}
	return config{databaseURL: database, testDatabase: strings.TrimPrefix(parsed.Path, "/")}
}

type startupExpiryTracer struct{ cancel context.CancelFunc }

func (tr startupExpiryTracer) TraceQueryStart(ctx context.Context, _ *pgx.Conn, data pgx.TraceQueryStartData) context.Context {
	if strings.HasPrefix(data.SQL, "SELECT uid FROM queue_tenants") {
		tr.cancel()
	}
	return ctx
}

func (startupExpiryTracer) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

func cancelStartupOnCleanup(t *testing.T, database string, cancel context.CancelFunc) *pgxpool.Config {
	t.Helper()
	cfg, err := pgxpool.ParseConfig(database)
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig.Tracer = startupExpiryTracer{cancel: cancel}
	return cfg
}

func TestIngestAndObserveShareOnePassBudget(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	pool := testPool(t)
	if _, err := pool.Exec(ctx, migrateBudgetSQL); err != nil {
		t.Fatal(err)
	}
	m := newMetrics()
	rt := runtime{config: config{poll: time.Minute}, m: m,
		budget: &readBudget{pool: pool, clock: clock.System{}, hour: 2, day: 2, metrics: m}}
	budget := &passBudget{}
	rt.pollOnce(ctx, budget, []func(context.Context) error{
		func(context.Context) error {
			if !budget.Take(2) {
				t.Error("ingest could not spend the available pass budget")
			}
			return nil
		},
		func(context.Context) error {
			if budget.Take(1) {
				t.Error("observe spent an additional document on the same pass budget")
			}
			return shadow.ErrBudgetSpent
		},
		func(context.Context) error {
			t.Error("maintenance started after the budget stopped the passes")
			return nil
		},
	})
}
