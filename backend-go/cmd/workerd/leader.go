package main

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// leader elects one workerd replica to take fleet-wide samples that read the whole
// database. A dedicated connection holds a session advisory lock (the two-integer key
// space is distinct from queue's bigint keys and batchshadowd's 1651733352). A dead
// connection or a failed probe frees the lock and the replica stops reporting at once.
type leader struct {
	dsn         string
	recovery    bool
	secondError bool
	retention   bool // the background count
	prune       bool // the operator command
	mu          sync.Mutex
	conn        *pgx.Conn
	held        bool
}

const leaderLockClass, leaderLockObject = 1651733353, 1

// Acquire reports whether this replica leads now, taking the lock if it is free.
func (l *leader) Acquire(ctx context.Context) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	bound, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if l.conn != nil {
		if l.conn.Ping(bound) == nil {
			return true
		}
		l.drop(ctx)
	}
	cfg, err := pgxpool.ParseConfig(l.dsn)
	if err != nil {
		return false
	}
	if err = pg.DetectDisconnects(bound, cfg.ConnConfig); err != nil {
		return false
	}
	conn, err := pgx.ConnectConfig(bound, cfg.ConnConfig)
	if err != nil {
		return false
	}
	object := leaderLockObject
	switch {
	case l.recovery:
		object++
	case l.secondError:
		object += 2
	case l.retention:
		object += 3
	case l.prune:
		object += 4
	}
	var locked bool
	if err := conn.QueryRow(bound, "SELECT pg_try_advisory_lock($1,$2)", leaderLockClass, object).Scan(&locked); err != nil || !locked {
		closeConn(ctx, conn)
		return false
	}
	l.conn, l.held = conn, true
	return true
}

// Leading is the last answer, without touching the database.
func (l *leader) Leading() bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.held
}

func (l *leader) drop(ctx context.Context) {
	closeConn(ctx, l.conn)
	l.conn, l.held = nil, false
}

// Close gives up leadership.
func (l *leader) Close(ctx context.Context) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.conn != nil {
		closeConn(ctx, l.conn)
		l.conn, l.held = nil, false
	}
}

func closeConn(ctx context.Context, conn *pgx.Conn) {
	cleanup, cancel := pg.Cleanup(ctx, 3*time.Second)
	defer cancel()
	if err := conn.Close(cleanup); err != nil {
		slog.Warn("sampler leader connection did not close cleanly")
	}
}

func (l *leader) collector() prometheus.Collector {
	return prometheus.NewGaugeFunc(prometheus.GaugeOpts{
		Name: "omi_go_batch_sampler_leader",
		Help: "1 while this replica holds the lock that lets it take fleet-wide Go Batch samples (unpublished sessions, ages, held audio); exactly one replica should report 1.",
	}, func() float64 {
		if l.Leading() {
			return 1
		}
		return 0
	})
}
