package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"strconv"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const (
	// retentionFailures is how many batches in a row may fail before a pass or a command stops.
	retentionFailures = 3
	retentionDays     = 21
	retentionRows     = 500
	retentionPause    = 500 * time.Millisecond
	retentionTimeout  = 5 * time.Second
)

// chunkRetention is GO_SESSION_CHUNKS_RETENTION_*. The background pass only counts: nothing here can make it
// delete. Deleting takes the session-chunks-retention command.
type chunkRetention struct {
	on       bool
	policy   sessionstore.RetentionPolicy
	batches  int
	interval time.Duration
	pause    time.Duration
}

func readChunkRetention(lookup lookupEnv) (chunkRetention, error) {
	if raw, _ := lookup("GO_SESSION_CHUNKS_RETENTION_ENABLED"); !captureconfig.DefaultOn(raw) {
		return chunkRetention{}, nil
	}
	var err error
	number := func(name string, initial, low, high int) int {
		name = "GO_SESSION_CHUNKS_RETENTION_" + name
		raw, _ := lookup(name)
		if raw == "" {
			return initial
		}
		n, parseErr := strconv.Atoi(raw)
		if parseErr != nil || n < low || n > high {
			err = errors.Join(err, fmt.Errorf("%s must be %d to %d", name, low, high))
		}
		return n
	}
	r := chunkRetention{
		on:       true,
		batches:  number("BATCHES", 5, 1, 100),
		interval: time.Duration(number("INTERVAL_SECONDS", 300, 10, 86400)) * time.Second,
		pause:    time.Duration(number("PAUSE_MS", int(retentionPause/time.Millisecond), 0, 60000)) * time.Millisecond,
		policy: sessionstore.RetentionPolicy{
			DryRun:           true,
			Age:              time.Duration(number("DAYS", retentionDays, int(sessionstore.RetentionFloor/(24*time.Hour)), 3650)) * 24 * time.Hour,
			Rows:             number("BATCH_ROWS", retentionRows, 1, sessionstore.MaxRetentionRows),
			StatementTimeout: time.Duration(number("STATEMENT_TIMEOUT_MS", int(retentionTimeout/time.Millisecond), 100, 30000)) * time.Millisecond,
		},
	}
	if err != nil {
		return chunkRetention{}, err
	}
	return r, nil
}

// chunkCounter walks session_chunks on the one replica that holds its lock. It logs and counts totals only.
type chunkCounter struct {
	setting chunkRetention
	store   *sessionstore.Store
	leader  *leader
	logger  *slog.Logger
	rows    *prometheus.CounterVec
	walks   prometheus.Counter

	at               sessionstore.RetentionCursor
	eligible, failed int
}

func newChunkCounter(setting chunkRetention, store *sessionstore.Store, dsn string, registry prometheus.Registerer, logger *slog.Logger) *chunkCounter {
	if !setting.on {
		return nil
	}
	setting.policy.DryRun = true
	c := &chunkCounter{setting: setting, store: store, leader: &leader{dsn: dsn, retention: true}, logger: logger,
		rows: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_go_batch_chunk_retention_rows_total",
			Help: "Settled session_chunks rows past retention that the background count found. Every walk counts them again. None are deleted.",
		}, []string{"outcome"}),
		walks: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_go_batch_chunk_retention_walks_total",
			Help: "Walks of the whole session_chunks table by the background count in which every batch succeeded.",
		})}
	c.rows.WithLabelValues("eligible")
	registry.MustRegister(c.rows, c.walks)
	return c
}

// start runs nothing when the count is off.
func (c *chunkCounter) start(ctx context.Context, group *sync.WaitGroup, tick func(time.Duration, func(context.Context) error)) {
	if c == nil {
		return
	}
	group.Go(func() {
		defer c.leader.Close(ctx)
		tick(c.setting.interval, c.pass)
	})
}

// pass runs a bounded number of batches, then waits for the next tick. It stops early at the end of a walk, so
// a small table is not read over and over. One batch that fails is passed by. Several in a row mean that the
// database is busy, so the rest waits.
func (c *chunkCounter) pass(ctx context.Context) error {
	failures := 0
	var last error
	for i := range c.setting.batches {
		if i > 0 {
			if err := pauseRecovery(ctx, c.setting.pause); err != nil {
				return err
			}
		}
		if !c.leader.Acquire(ctx) {
			c.at, c.eligible, c.failed = sessionstore.RetentionCursor{}, 0, 0
			return last
		}
		batch, err := c.store.PruneChunks(ctx, c.leader.conn, time.Now(), &c.at, c.setting.policy)
		if err != nil {
			failures++
			c.failed++
			last = err
		} else {
			failures = 0
			c.eligible += batch.Eligible
			c.rows.WithLabelValues("eligible").Add(float64(batch.Eligible))
		}
		if batch.Done {
			c.finish()
			return last
		}
		if failures == retentionFailures {
			return last
		}
	}
	return last
}

// finish reports a walk. One with a failed batch skipped a part of the table, so it is not a complete count.
func (c *chunkCounter) finish() {
	c.logger.Info("session chunk retention count finished", "complete", c.failed == 0, "eligible", c.eligible, "failed_batches", c.failed)
	if c.failed == 0 {
		c.walks.Inc()
	}
	c.eligible, c.failed = 0, 0
}
