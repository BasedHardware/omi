package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"log/slog"
	"slices"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pythonbatch"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/shadowsink"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type runtime struct {
	config config
	store  *queue.Store
	sink   *shadowsink.Sink
	budget *readBudget
	clock  clock.Clock
	m      *metrics
}

func serve(ctx, startup context.Context, cfg config, store *queue.Store, sink *shadowsink.Sink, pool *pgxpool.Pool, c clock.Clock, m *metrics) (err error) {
	rt := runtime{config: cfg, store: store, sink: sink, clock: c, m: m,
		budget: &readBudget{pool: pool, clock: c, hour: cfg.readsPerHour, day: cfg.readsPerDay, metrics: m}}
	leader, err := rt.prepare(ctx, startup)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, closeLeader(ctx, leader)) }()
	// held ends only when leadership is lost. The tasks' context cannot say so: a signal or
	// another task's error may cancel it first.
	held, lost := context.WithCancel(context.WithoutCancel(ctx))
	defer lost()
	started := make(chan struct{})
	tasks := []func(context.Context) error{
		func(ctx context.Context) error { return watchLeader(ctx, leader, lost, m) },
		func(ctx context.Context) error {
			return serveHTTP(ctx, ":8080", healthHandler(ctx.Done(), readyAfter(started, rt.ready)))
		},
		func(ctx context.Context) error { return serveHTTP(ctx, ":9090", m.handler()) },
		func(ctx context.Context) error { rt.purge(ctx); return nil },
	}
	if cfg.ingest && len(cfg.cohort) != 0 {
		tasks = append(tasks, func(ctx context.Context) error { return rt.runActive(ctx, held, started) })
	} else {
		close(started)
	}
	sorted := slices.Clone(cfg.cohort)
	slices.Sort(sorted)
	hash := sha256.Sum256([]byte(strings.Join(sorted, "\n")))
	slog.Info("shadow leader started", "ingest", cfg.ingest, "cohort_size", len(sorted), "cohort_hash", fmt.Sprintf("%x", hash))
	return runTasks(ctx, tasks)
}

// Readiness and lock acquisition share the startup deadline. Cleanup owns the
// leader's lifetime so it can finish even after a large cohort removal.
func (rt runtime) prepare(ctx, startup context.Context) (*pgx.Conn, error) {
	if err := rt.ready(startup); err != nil {
		return nil, err
	}
	leader, err := acquireLeader(startup, rt.budget.pool)
	if err != nil {
		return nil, err
	}
	if err := rt.eraseRemovedOwners(ctx); err != nil {
		return nil, errors.Join(err, closeLeader(ctx, leader))
	}
	return leader, nil
}

func (rt runtime) ready(ctx context.Context) error {
	rt.m.postgresCall()
	if rt.store.Ready(ctx) != nil || rt.sink.Ready(ctx) != nil {
		return errors.New("shadow database migrations required")
	}
	var present bool
	if err := rt.budget.pool.QueryRow(ctx, "SELECT to_regclass('batch_shadow_read_budget') IS NOT NULL").Scan(&present); err != nil || !present {
		return errors.New("shadow read budget migration required")
	}
	return nil
}

func (rt runtime) runActive(ctx, held context.Context, started chan<- struct{}) (err error) {
	cfg := rt.config
	startup, cancel := context.WithTimeout(ctx, 20*time.Second)
	reader, err := openMeteredReader(startup, cfg, rt.budget)
	cancel()
	if err != nil {
		return err
	}
	defer func() {
		if reader.reader.Close() != nil {
			err = errors.Join(err, errors.New("shadow Firestore reader close failed"))
		}
	}()

	source := &pythonbatch.Source{
		R: reader, Clock: rt.clock, Namespace: cfg.namespace,
	}
	units := &batchunit.Service{
		Queue: rt.store, Speech: budgetSpeech{pythonbatch.ResultSpeech{Source: source}},
		Accounts: budgetAccounts{pythonbatch.Accounts{Source: source}}, Results: rt.sink, Observer: rt.sink, Keys: shadow.Key,
	}
	passLimit := &passBudget{}
	loops := &shadow.Service{
		Queue: rt.store, Python: source, Sink: rt.sink, Units: units, Clock: rt.clock, Budget: passLimit,
		Config: shadow.Config{Cohort: cfg.cohort, Namespace: cfg.namespace, MaxUnitsPerPass: cfg.maxUnits},
	}
	return runWorkers(ctx, held, rt.store, map[string]queue.Handler{
		batchunit.Kind: cohortHandler{units: units, cohort: cfg.cohort, budget: rt.budget},
	}, drainTime, func() {
		close(started)
		rt.poll(ctx, passLimit, func(ctx context.Context) error {
			_, err := loops.Poll(ctx)
			return err
		}, func(ctx context.Context) error {
			rt.m.postgresCall()
			return rt.store.CheckEntitlements(ctx, func(ctx context.Context, a queue.Admitting, owner string) (queue.EntitlementSnapshot, error) {
				if !slices.Contains(cfg.cohort, owner) {
					return queue.EntitlementSnapshot{}, queue.ErrErased
				}
				return units.Entitlement(ctx, a, owner)
			})
		})
	})
}

// drainTime leaves room in the pod's 35 s termination grace for the claim release (3 s)
// and for closing the reader and the leader session (3 s).
const drainTime = 20 * time.Second

// runWorkers runs workers while poll does. The end of ctx ends poll, never a running
// handler: Drain stops intake, gives handlers the grace, then cancels them and returns
// their leases. The end of held, which is the loss of leadership, ends the grace at any
// point, as another replica may now lead.
func runWorkers(ctx, held context.Context, store *queue.Store, handlers map[string]queue.Handler, grace time.Duration, poll func()) error {
	parent, cancelWorkers := context.WithCancel(context.WithoutCancel(ctx))
	defer cancelWorkers()
	workers, err := queue.Start(parent, store, handlers, func(error) { slog.Warn("shadow queue operation failed") })
	if err != nil {
		return errors.New("shadow worker registration failed")
	}
	defer workers.Stop()
	poll()
	drain, cancelDrain := context.WithTimeout(held, grace)
	defer cancelDrain()
	if workers.Drain(drain) != nil {
		return errors.New("shadow worker drain failed")
	}
	return nil
}

func (rt runtime) poll(ctx context.Context, budget *passBudget, passes ...func(context.Context) error) {
	ticker := time.NewTicker(rt.config.poll)
	defer ticker.Stop()
	for ctx.Err() == nil {
		rt.pollOnce(ctx, budget, passes)
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

func (rt runtime) pollOnce(ctx context.Context, budget *passBudget, passes []func(context.Context) error) {
	snapshot, cancel := context.WithTimeout(ctx, rt.config.poll)
	capacity, _, err := rt.budget.capacity(snapshot, rt.budget.pool, rt.budget.minute())
	cancel()
	if err != nil {
		if ctx.Err() == nil {
			slog.Warn("shadow read budget unavailable")
		}
		return
	}
	budget.remaining = capacity
	for _, pass := range passes {
		passCtx, cancel := context.WithTimeout(ctx, rt.config.poll)
		err := rt.budget.available(passCtx)
		if err == nil {
			err = pass(passCtx)
		}
		cancel()
		if errors.Is(err, shadow.ErrBudgetSpent) {
			rt.m.budgetStopped.Inc()
			return
		}
		if errors.Is(err, errReadBudget) {
			return
		}
		if err != nil && ctx.Err() == nil {
			slog.Warn("shadow pass failed")
		}
	}
}

func (rt runtime) purge(ctx context.Context) {
	ticker := time.NewTicker(time.Hour)
	defer ticker.Stop()
	for ctx.Err() == nil {
		purge, cancel := context.WithTimeout(ctx, 30*time.Second)
		_, err := rt.sink.Purge(purge, rt.clock.Now().Add(-rt.config.retention))
		err = errors.Join(err, rt.budget.purge(purge))
		cancel()
		if err != nil && ctx.Err() == nil {
			slog.Warn("shadow retention purge failed")
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
