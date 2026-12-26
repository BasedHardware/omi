package main

import (
	"context"
	"log/slog"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestPrivacyMigrationYieldsToSessionWriter(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy())
	ctx, cancel := context.WithTimeout(t.Context(), 8*time.Second)
	defer cancel()
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	migrate := func() error { return migrateWorkerd(ctx, h.Store, h.URL, slog.New(slog.DiscardHandler)) }
	if err = migrate(); err != nil {
		t.Fatal(err)
	}
	// Force a real replay so the migration needs to replace the trigger.
	if _, err = pool.Exec(ctx, `COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS NULL;
		INSERT INTO queue_tenants(uid) VALUES ('test');
		INSERT INTO sessions(uid, session_id, capture_start_s, capture_end_s) VALUES ('test','first',1,2)`); err != nil {
		t.Fatal(err)
	}
	blocker, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := blocker.Rollback(ctx); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	// Hold the table lock a concurrent writer takes, without locking the test row.
	if _, err = blocker.Exec(ctx, "LOCK TABLE sessions IN ROW EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { done <- migrate() }()
	// Start the live write partway into the migration's wait, allowing for scheduling jitter.
	for {
		var waiting bool
		if err = pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM pg_locks
			WHERE relation='sessions'::regclass AND NOT granted AND waitstart < clock_timestamp()-interval '100 ms'
			AND $1 = ANY(pg_blocking_pids(pid)))`, int(blocker.Conn().PgConn().PID())).Scan(&waiting); err != nil {
			t.Fatal(err)
		}
		if waiting {
			break
		}
		select {
		case err = <-done:
			t.Fatalf("migration exited before waiting: %v", err)
		case <-time.After(5 * time.Millisecond):
		}
	}
	write, stop := context.WithTimeout(ctx, 500*time.Millisecond)
	defer stop()
	start := time.Now()
	tag, err := pool.Exec(write, "UPDATE sessions SET capture_end_s=3 WHERE uid='test' AND session_id='first'")
	elapsed := time.Since(start)
	if err != nil || tag.RowsAffected() != 1 || elapsed < 50*time.Millisecond || elapsed > 500*time.Millisecond {
		t.Fatalf("writer must queue and finish inside its deadline: elapsed=%s err=%v", elapsed, err)
	}
	t.Logf("session write waited %s", elapsed)
	if err = <-done; err == nil || err.Error() != "privacy_migration_lock_timeout" {
		t.Fatalf("migration returned %v", err)
	}
}
