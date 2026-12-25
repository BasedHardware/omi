package sessionprivacy

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func openTestStore(t *testing.T) Store {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	// Apply the session schema that this adapter joins and fences.
	files, err := filepath.Glob("../sessionstore/migrations/*.sql")
	if err != nil || len(files) == 0 {
		t.Fatalf("session migrations: %v", err)
	}
	for _, file := range files {
		sql, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(t.Context(), string(sql)); err != nil {
			t.Fatalf("%s: %v", file, err)
		}
	}
	s := New(pool)
	if err := s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	return s
}

func TestPrivacyMigrationBoundsAdvisoryWait(t *testing.T) {
	s := openTestStore(t)
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	holder, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := holder.Rollback(t.Context()); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if _, err = holder.Exec(ctx, "SELECT pg_advisory_xact_lock(1347375698, 2)"); err != nil {
		t.Fatal(err)
	}
	err = s.Migrate(ctx)
	if pgErr, ok := errors.AsType[*pgconn.PgError](err); !ok || pgErr.Code != "55P03" {
		t.Fatalf("advisory lock: got %v, want lock_not_available", err)
	}
}

// A migration that cannot get a table lock gives up quickly, changes nothing and can run again.
func TestMigrateGivesUpOnABusyTable(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, "ALTER TABLE session_owner_privacy DROP COLUMN withheld_text; ALTER TABLE session_chunks DROP COLUMN staging_wait_reason"); err != nil {
		t.Fatal(err)
	}
	reader, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = reader.Exec(ctx, "SELECT FROM session_chunks LIMIT 1"); err != nil {
		t.Fatal(err)
	}
	var pgErr *pgconn.PgError
	if err = s.Migrate(ctx); !errors.As(err, &pgErr) || pgErr.Code != "55P03" {
		t.Fatalf("migrate against a busy table = %v, want lock_not_available", err)
	}
	if err = reader.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if s.PurgeReady(ctx) == nil {
		t.Fatal("a failed migration left part of its schema")
	}
	if err = errors.Join(s.Migrate(ctx), s.PurgeReady(ctx)); err != nil {
		t.Fatalf("second run: %v", err)
	}
}

type removeFunc = func(context.Context, string, string) error

// noHold erases for owners without a legal hold.
func noHold(remove removeFunc) Eraser {
	return Eraser{Remove: remove, Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
		return false, func(context.Context) error { return nil }, nil
	}}
}

func TestLatestNoticeWins(t *testing.T) {
	store := openTestStore(t)
	now := time.Date(2026, 12, 4, 0, 0, 0, 123456000, time.UTC)
	newer := Notice{UID: "owner", Revision: now, Generation: 1, MemoToken: "token", Refused: true}
	older := Notice{UID: "owner", Revision: now.Add(-time.Microsecond), Generation: 1}
	for _, notice := range []Notice{newer, older, newer} {
		if err := store.Apply(t.Context(), notice); err != nil {
			t.Fatal(err)
		}
	}
	var refused bool
	var token string
	err := store.pool.QueryRow(t.Context(),
		"SELECT refused,memo_token FROM session_owner_privacy WHERE uid=$1", "owner").Scan(&refused, &token)
	if err != nil || !refused || token != "token" {
		t.Fatalf("latest policy lost: refused=%v token=%q err=%v", refused, token, err)
	}
}
