package main

import (
	"bytes"
	"context"
	"log/slog"
	"maps"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const retentionPrefix = "GO_SESSION_CHUNKS_RETENTION_"

func TestChunkRetentionSettings(t *testing.T) {
	read := func(settings map[string]string) (chunkRetention, error) {
		env := preflightFullEnv()
		for name, value := range settings {
			env[retentionPrefix+name] = value
		}
		var cfg sessionConfig
		err := cfg.readAll(envLookup(env))
		return cfg.chunkRetention, err
	}
	defaults := chunkRetention{on: true, batches: 5, interval: 5 * time.Minute, pause: 500 * time.Millisecond,
		policy: sessionstore.RetentionPolicy{Age: 21 * 24 * time.Hour, Rows: 500, DryRun: true, StatementTimeout: 5 * time.Second}}
	// On by default. No setting can make the background pass delete.
	for _, settings := range []map[string]string{{}, {"ENABLED": ""}, {"ENABLED": "true"}, {"ENABLED": "typo"}, {"DRY_RUN": "false"}} {
		if got, err := read(settings); err != nil || got != defaults {
			t.Errorf("%v: %+v %v", settings, got, err)
		}
	}
	for _, value := range []string{"false", "FALSE ", "off", "0", "no"} {
		if got, err := read(map[string]string{"ENABLED": value, "DAYS": "1"}); err != nil || got != (chunkRetention{}) {
			t.Errorf("%q did not stop it: %+v %v", value, got, err)
		}
	}
	all := map[string]string{"DAYS": "14", "BATCH_ROWS": "1000", "BATCHES": "100",
		"INTERVAL_SECONDS": "10", "PAUSE_MS": "0", "STATEMENT_TIMEOUT_MS": "100"}
	want := chunkRetention{on: true, batches: 100, interval: 10 * time.Second,
		policy: sessionstore.RetentionPolicy{Age: 14 * 24 * time.Hour, Rows: 1000, DryRun: true, StatementTimeout: 100 * time.Millisecond}}
	if got, err := read(all); err != nil || got != want {
		t.Errorf("bounds: %+v %v", got, err)
	}
	for name, values := range map[string][]string{
		"DAYS": {"13", "0", "-21", "21d", "3651"}, "BATCH_ROWS": {"0", "1001", "x"}, "BATCHES": {"0", "101"},
		"INTERVAL_SECONDS": {"9", "86401", "1m"}, "PAUSE_MS": {"-1", "60001"}, "STATEMENT_TIMEOUT_MS": {"0", "99", "30001"},
	} {
		for _, value := range values {
			settings := maps.Clone(all)
			settings[name] = value
			if got, err := read(settings); err == nil || got != (chunkRetention{}) {
				t.Errorf("accepted %s=%q: %+v", name, value, got)
			}
		}
	}
}

func TestChunkCounterIsAbsentWhenOff(t *testing.T) {
	registry := prometheus.NewRegistry()
	c := newChunkCounter(chunkRetention{}, nil, "", registry, slog.New(slog.DiscardHandler))
	var group sync.WaitGroup
	c.start(t.Context(), &group, func(time.Duration, func(context.Context) error) { t.Error("started") })
	group.Wait()
	if found, err := registry.Gather(); c != nil || err != nil || len(found) != 0 {
		t.Fatal(c, found, err)
	}
}

// retentionBench is a migrated database with 25 rows past retention and 5 recent ones.
type retentionBench struct {
	url  string
	pool *pgxpool.Pool
}

func newRetentionBench(t *testing.T) retentionBench {
	t.Helper()
	ctx := t.Context()
	b := retentionBench{url: pgtest.New(t)}
	q, err := queue.Open(ctx, b.url, queuetest.Policy(), nil, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(q.Close)
	if err = migrateWorkerd(ctx, q, b.url, slog.New(slog.DiscardHandler)); err != nil {
		t.Fatal(err)
	}
	if b.pool, err = pgxpool.New(ctx, b.url); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(b.pool.Close)
	b.exec(t, `INSERT INTO queue_tenants(uid) VALUES ('private-owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_chunk_at,summary_at)
 VALUES ('private-owner','private-session','private-card',0,1,1,1,now()-interval '100 days',now()),
  ('private-owner','private-new','private-other',0,1,1,1,now(),now());
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,settled_at,audio_state,object_uri,object_generation)
 SELECT 'private-owner',CASE WHEN n>25 THEN 'private-new' ELSE 'private-session' END,'private-piece'||n,'complete',0,1,at,at,'saved','gs://private-bucket/x',1
 FROM generate_series(1,30) n CROSS JOIN LATERAL (SELECT now()-CASE WHEN n>25 THEN 1 ELSE 100 END*interval '1 day' AS at) a`)
	return b
}

func (b retentionBench) exec(t *testing.T, sql string) {
	t.Helper()
	if _, err := b.pool.Exec(t.Context(), sql); err != nil {
		t.Fatal(err)
	}
}

func (b retentionBench) left(t *testing.T) (n int) {
	t.Helper()
	if err := b.pool.QueryRow(t.Context(), "SELECT count(*) FROM session_chunks").Scan(&n); err != nil {
		t.Fatal(err)
	}
	return n
}

func TestChunkCounterNeverDeletes(t *testing.T) {
	ctx := t.Context()
	b := newRetentionBench(t)
	var logs bytes.Buffer
	open := func() *chunkCounter {
		// Even a policy that asks for deletion only counts here.
		setting := chunkRetention{on: true, batches: 2, interval: time.Minute, policy: sessionstore.RetentionPolicy{
			Age: 21 * 24 * time.Hour, Rows: 10, StatementTimeout: 5 * time.Second}}
		c := newChunkCounter(setting, sessionstore.New(nil, nil), b.url, prometheus.NewRegistry(), slog.New(slog.NewTextHandler(&logs, nil)))
		t.Cleanup(func() { c.leader.Close(context.WithoutCancel(ctx)) })
		return c
	}
	check := func(c *chunkCounter, eligible, walks float64) {
		t.Helper()
		if err := c.pass(ctx); err != nil {
			t.Fatal(err)
		}
		if got := counted(t, c.rows.WithLabelValues("eligible")); got != eligible || counted(t, c.walks) != walks || b.left(t) != 30 {
			t.Fatalf("eligible %v, walks %v, %d rows left", got, counted(t, c.walks), b.left(t))
		}
	}
	first := open()
	check(first, 20, 0) // Two batches a pass.
	check(first, 25, 1) // The walk ends early.
	// Another replica waits for the lock, and starts from the beginning when it gets it.
	second := open()
	check(second, 0, 0)
	first.leader.Close(ctx)
	check(second, 20, 0)
	check(second, 25, 1)
	if text := logs.String(); strings.Contains(text, "private") || !strings.Contains(text, "complete=true eligible=25 failed_batches=0") {
		t.Fatal(text)
	}
	// Failures are bounded, and a walk that had one is not a complete count.
	second.failed = 1
	second.setting.batches = 100
	check(second, 50, 1)
	if !strings.Contains(logs.String(), "complete=false eligible=25 failed_batches=1") {
		t.Fatal(logs.String())
	}
	b.exec(t, "DROP TABLE recordings")
	if err := second.pass(ctx); err == nil || second.failed != retentionFailures {
		t.Fatal(second.failed, err)
	}
}
