package main

import (
	"context"
	"log/slog"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestPrivacyMigrationYieldsToSessionWriter(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy())
	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	migrate := func() error {
		// Too little time for a second try.
		once, stop := context.WithTimeout(ctx, privacyMigrationRoom/2)
		defer stop()
		return migrateWorkerd(once, h.Store, h.URL, slog.New(slog.DiscardHandler))
	}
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
	// The blocker never lets go, so the writer finishes only if the migration gives up its wait.
	// A slow machine can start the write after that; such a round proves nothing, so run another.
	for range 10 {
		if elapsed := writeDuringMigration(ctx, t, pool, blocker, migrate); elapsed >= 50*time.Millisecond {
			t.Logf("session write waited %s", elapsed)
			return
		}
	}
	t.Fatal("no write queued behind the migration")
}

// writeDuringMigration starts a write partway into the migration's lock wait and returns how long it took.
func writeDuringMigration(ctx context.Context, t *testing.T, pool *pgxpool.Pool, blocker pgx.Tx, migrate func() error) time.Duration {
	t.Helper()
	done := make(chan error, 1)
	go func() { done <- migrate() }()
	// Start the live write partway into the migration's wait, allowing for scheduling jitter.
	for {
		var waiting bool
		if err := pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM pg_locks
			WHERE relation='sessions'::regclass AND NOT granted AND waitstart < clock_timestamp()-interval '100 ms'
			AND $1 = ANY(pg_blocking_pids(pid)))`, int(blocker.Conn().PgConn().PID())).Scan(&waiting); err != nil {
			t.Fatal(err)
		}
		if waiting {
			break
		}
		select {
		case err := <-done:
			if err == nil || err.Error() != "privacy_migration_lock_timeout" {
				t.Fatalf("migration exited before waiting: %v", err)
			}
			return 0 // It gave up between two looks.
		case <-time.After(5 * time.Millisecond):
		}
	}
	// Far above the 500 ms lock limit and far below a wait on the blocker, which has no end.
	write, stop := context.WithTimeout(ctx, 3*time.Second)
	defer stop()
	start := time.Now()
	tag, err := pool.Exec(write, "UPDATE sessions SET capture_end_s=3 WHERE uid='test' AND session_id='first'")
	elapsed := time.Since(start)
	if err != nil || tag.RowsAffected() != 1 {
		t.Fatalf("writer must finish inside its deadline: elapsed=%s err=%v", elapsed, err)
	}
	if err = <-done; err == nil || err.Error() != "privacy_migration_lock_timeout" {
		t.Fatalf("migration returned %v", err)
	}
	return elapsed
}

func TestPrivacyMigrationTriesAgainAfterALockTimeout(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy())
	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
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
	if _, err = pool.Exec(ctx, "COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS NULL"); err != nil {
		t.Fatal(err)
	}
	blocker, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = blocker.Exec(ctx, "LOCK TABLE sessions IN ROW EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	released := make(chan error, 1)
	time.AfterFunc(time.Second, func() { released <- blocker.Rollback(ctx) })
	start := time.Now()
	if err = migrate(); err != nil {
		t.Fatal(err)
	}
	if err = <-released; err != nil {
		t.Fatal(err)
	}
	if elapsed := time.Since(start); elapsed < privacyMigrationPause {
		t.Fatalf("succeeded after %s without losing the lock race", elapsed)
	}
	var recorded bool
	if err = pool.QueryRow(ctx, "SELECT obj_description('session_publication_targets(timestamptz,integer)'::regprocedure, 'pg_proc') IS NOT NULL").Scan(&recorded); err != nil || !recorded {
		t.Fatalf("schema hash recorded: %v, %v", recorded, err)
	}
}
