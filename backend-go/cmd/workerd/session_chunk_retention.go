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

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// retentionFailures is how many batches in a row may fail before a pass stops.
const retentionFailures = 3

// chunkRetention is GO_SESSION_CHUNKS_RETENTION_*. Its zero value deletes and counts nothing.
type chunkRetention struct {
	on       bool
	policy   sessionstore.RetentionPolicy
	batches  int
	interval time.Duration
	pause    time.Duration
}

// readChunkRetention is off unless ENABLED is exactly true, and then only counts unless DRY_RUN is exactly
// false. A malformed or out-of-range setting stops the start: a typing mistake must never delete rows.
func readChunkRetention(lookup lookupEnv) (chunkRetention, error) {
	const prefix = "GO_SESSION_CHUNKS_RETENTION_"
	on, err := strictSwitch(lookup, prefix+"ENABLED", false)
	if err != nil || !on {
		return chunkRetention{}, err
	}
	r := chunkRetention{on: true}
	dry, dryErr := strictSwitch(lookup, prefix+"DRY_RUN", true)
	r.policy.DryRun = dry
	number := func(name string, initial, low, high int) int {
		raw, _ := lookup(prefix + name)
		if raw == "" {
			return initial
		}
		n, parseErr := strconv.Atoi(raw)
		if parseErr != nil || n < low || n > high {
			err = errors.Join(err, fmt.Errorf("%s%s must be %d to %d", prefix, name, low, high))
		}
		return n
	}
	const day = 24 * time.Hour
	r.policy.Age = time.Duration(number("DAYS", 21, int(sessionstore.RetentionFloor/day), 3650)) * day
	r.policy.Rows = number("BATCH_ROWS", 500, 1, sessionstore.MaxRetentionRows)
	r.batches = number("BATCHES", 10, 1, 100)
	r.interval = time.Duration(number("INTERVAL_SECONDS", 60, 10, 86400)) * time.Second
	r.pause = time.Duration(number("PAUSE_MS", 250, 0, 60000)) * time.Millisecond
	r.policy.StatementTimeout = time.Duration(number("STATEMENT_TIMEOUT_MS", 5000, 100, 30000)) * time.Millisecond
	if err = errors.Join(dryErr, err); err != nil {
		return chunkRetention{}, err
	}
	return r, nil
}

func strictSwitch(lookup lookupEnv, name string, initial bool) (bool, error) {
	switch raw, _ := lookup(name); raw {
	case "":
		return initial, nil
	case "true":
		return true, nil
	case "false":
		return false, nil
	}
	return false, errors.New(name + " must be true or false")
}

// chunkPruner walks session_chunks on the one replica that holds its lock. It logs and counts totals only.
type chunkPruner struct {
	setting chunkRetention
	store   *sessionstore.Store
	leader  *leader
	logger  *slog.Logger
	rows    *prometheus.CounterVec
	walks   prometheus.Counter

	at                sessionstore.RetentionCursor
	eligible, deleted int
	failed            int
}

func newChunkPruner(setting chunkRetention, store *sessionstore.Store, dsn string, registry prometheus.Registerer, logger *slog.Logger) *chunkPruner {
	if !setting.on {
		return nil
	}
	p := &chunkPruner{setting: setting, store: store, leader: &leader{dsn: dsn, retention: true}, logger: logger,
		rows: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_go_batch_chunk_retention_rows_total",
			Help: "Settled session_chunks rows past retention: eligible ones found, in a dry run too, and those deleted. skipped were locked or changed.",
		}, []string{"outcome"}),
		walks: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_go_batch_chunk_retention_walks_total",
			Help: "Complete walks of session_chunks by the retention pass.",
		})}
	for _, outcome := range []string{"eligible", "deleted", "skipped"} {
		p.rows.WithLabelValues(outcome)
	}
	registry.MustRegister(p.rows, p.walks)
	logger.Info("session chunk retention on", "dry_run", setting.policy.DryRun, "days", setting.policy.Age.Hours()/24,
		"batch_rows", setting.policy.Rows, "batches", setting.batches, "interval", setting.interval)
	return p
}

// start runs nothing when retention is off.
func (p *chunkPruner) start(ctx context.Context, group *sync.WaitGroup, tick func(time.Duration, func(context.Context) error)) {
	if p == nil {
		return
	}
	group.Go(func() {
		defer p.leader.Close(ctx)
		tick(p.setting.interval, p.pass)
	})
}

// pass runs a bounded number of batches, then waits for the next tick. It stops early at the end of a walk, so
// a small table is not read over and over. One batch that fails is passed by. Several in a row mean that the
// database is busy, so the rest waits.
func (p *chunkPruner) pass(ctx context.Context) error {
	failures := 0
	var last error
	for i := range p.setting.batches {
		if i > 0 {
			if err := pauseRecovery(ctx, p.setting.pause); err != nil {
				return err
			}
		}
		// The lock's own connection does the work, so a replica that lost the lock cannot commit a batch.
		if !p.leader.Acquire(ctx) {
			p.at, p.eligible, p.deleted, p.failed = sessionstore.RetentionCursor{}, 0, 0, 0
			return last
		}
		batch, err := p.store.PruneChunks(ctx, p.leader.conn, time.Now(), &p.at, p.setting.policy)
		if err != nil {
			failures++
			p.failed++
			last = err
		} else {
			failures = 0
			p.count(batch)
		}
		if batch.Done {
			p.logger.Info("session chunk retention walk finished", "dry_run", p.setting.policy.DryRun,
				"eligible", p.eligible, "deleted", p.deleted, "failed_batches", p.failed)
			p.walks.Inc()
			p.eligible, p.deleted, p.failed = 0, 0, 0
			return last
		}
		if failures == retentionFailures {
			return last
		}
	}
	return last
}

func (p *chunkPruner) count(batch sessionstore.RetentionBatch) {
	p.eligible += batch.Eligible
	p.deleted += batch.Deleted
	p.rows.WithLabelValues("eligible").Add(float64(batch.Eligible))
	p.rows.WithLabelValues("deleted").Add(float64(batch.Deleted))
	if !p.setting.policy.DryRun {
		p.rows.WithLabelValues("skipped").Add(float64(batch.Eligible - batch.Deleted))
	}
}
