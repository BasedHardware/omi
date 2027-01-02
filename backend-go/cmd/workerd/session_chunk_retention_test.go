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
	// Off by default, and nothing but true turns it on.
	for _, settings := range []map[string]string{
		{}, {"ENABLED": ""}, {"ENABLED": "false"}, {"DRY_RUN": "false", "DAYS": "30"}, {"ENABLED": "false", "DAYS": "1"},
	} {
		if got, err := read(settings); err != nil || got != (chunkRetention{}) {
			t.Errorf("%v: %+v %v", settings, got, err)
		}
	}
	defaults := chunkRetention{on: true, batches: 10, interval: time.Minute, pause: 250 * time.Millisecond,
		policy: sessionstore.RetentionPolicy{Age: 21 * 24 * time.Hour, Rows: 500, DryRun: true, StatementTimeout: 5 * time.Second}}
	if got, err := read(map[string]string{"ENABLED": "true"}); err != nil || got != defaults {
		t.Errorf("enabled: %+v %v", got, err)
	}
	all := map[string]string{"ENABLED": "true", "DRY_RUN": "false", "DAYS": "14", "BATCH_ROWS": "1000", "BATCHES": "100",
		"INTERVAL_SECONDS": "10", "PAUSE_MS": "0", "STATEMENT_TIMEOUT_MS": "100"}
	want := chunkRetention{on: true, batches: 100, interval: 10 * time.Second,
		policy: sessionstore.RetentionPolicy{Age: 14 * 24 * time.Hour, Rows: 1000, StatementTimeout: 100 * time.Millisecond}}
	if got, err := read(all); err != nil || got != want {
		t.Errorf("bounds: %+v %v", got, err)
	}
	for name, values := range map[string][]string{
		"ENABLED": {"on", "1", "TRUE", "true ", "yes"}, "DRY_RUN": {"off", "0", "False", "no"},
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

func TestChunkPrunerIsAbsentWhenOff(t *testing.T) {
	registry := prometheus.NewRegistry()
	p := newChunkPruner(chunkRetention{}, nil, "", registry, slog.New(slog.DiscardHandler))
	var group sync.WaitGroup
	p.start(t.Context(), &group, func(time.Duration, func(context.Context) error) { t.Error("started") })
	group.Wait()
	if found, err := registry.Gather(); p != nil || err != nil || len(found) != 0 {
		t.Fatal(p, found, err)
	}
}

func TestChunkPrunerPass(t *testing.T) {
	ctx := t.Context()
	url := pgtest.New(t)
	q, err := queue.Open(ctx, url, queuetest.Policy(), nil, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(q.Close)
	if err = migrateWorkerd(ctx, q, url, slog.New(slog.DiscardHandler)); err != nil {
		t.Fatal(err)
	}
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	if _, err = pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('private-owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_chunk_at,summary_at)
 VALUES ('private-owner','private-session','private-card',0,1,1,1,now()-interval '100 days',now());
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,settled_at,audio_state,object_uri,object_generation)
 SELECT 'private-owner','private-session','private-piece'||n,'complete',0,1,at,at,'saved','gs://private-bucket/x',1
 FROM generate_series(1,25) n,(SELECT now()-interval '100 days' AS at) a`); err != nil {
		t.Fatal(err)
	}
	left := func() (n int) {
		t.Helper()
		if scanErr := pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks").Scan(&n); scanErr != nil {
			t.Fatal(scanErr)
		}
		return n
	}
	var logs bytes.Buffer
	open := func(dry bool) *chunkPruner {
		setting := chunkRetention{on: true, batches: 2, interval: time.Minute, policy: sessionstore.RetentionPolicy{
			Age: 21 * 24 * time.Hour, Rows: 10, DryRun: dry, StatementTimeout: 5 * time.Second}}
		p := newChunkPruner(setting, sessionstore.New(pool, q), url, prometheus.NewRegistry(), slog.New(slog.NewTextHandler(&logs, nil)))
		t.Cleanup(func() { p.leader.Close(context.WithoutCancel(ctx)) })
		return p
	}
	check := func(p *chunkPruner, eligible, deleted, walks float64, rows int) {
		t.Helper()
		if passErr := p.pass(ctx); passErr != nil {
			t.Fatal(passErr)
		}
		got := [3]float64{counted(t, p.rows.WithLabelValues("eligible")), counted(t, p.rows.WithLabelValues("deleted")), counted(t, p.walks)}
		if got != [3]float64{eligible, deleted, walks} || left() != rows {
			t.Fatalf("eligible, deleted, walks = %v and %d rows left, want %v %v %v and %d", got, left(), eligible, deleted, walks, rows)
		}
	}
	dry := open(true)
	check(dry, 20, 0, 0, 25) // Two batches a pass.
	check(dry, 25, 0, 1, 25) // The walk ends early.
	// Another replica waits for the lock, and starts from the beginning when it gets it.
	live := open(false)
	check(live, 0, 0, 0, 25)
	dry.leader.Close(ctx)
	check(live, 20, 20, 0, 5)
	check(live, 25, 25, 1, 0)
	if counted(t, live.rows.WithLabelValues("skipped")) != 0 {
		t.Fatal("skipped rows that nothing held")
	}
	if text := logs.String(); strings.Contains(text, "private") || !strings.Contains(text, "eligible=25 deleted=25 failed_batches=0") ||
		!strings.Contains(text, "dry_run=true eligible=25 deleted=0") {
		t.Fatal(text)
	}
	// Failures are bounded too, and reported.
	if _, err = pool.Exec(ctx, "DROP TABLE recordings"); err != nil {
		t.Fatal(err)
	}
	live.setting.batches = 100
	if err = live.pass(ctx); err == nil || live.failed != retentionFailures {
		t.Fatal(live.failed, err)
	}
}
