package sessionprivacy

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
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
	if err = s.Migrate(ctx); err != nil {
		t.Fatalf("unchanged migration waited for advisory lock: %v", err)
	}
	if _, err = s.pool.Exec(ctx, "COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS NULL"); err != nil {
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
	if _, err := s.pool.Exec(ctx, `COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS NULL;
		ALTER TABLE session_owner_privacy DROP COLUMN withheld_text;
		ALTER TABLE session_chunks DROP COLUMN staging_wait_reason`); err != nil {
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
	if got := migrationComment(t, s); got != "" {
		t.Fatalf("failed migration recorded %q", got)
	}
	if s.PurgeReady(ctx) == nil {
		t.Fatal("a failed migration left part of its schema")
	}
	if err = errors.Join(s.Migrate(ctx), s.PurgeReady(ctx)); err != nil {
		t.Fatalf("second run: %v", err)
	}
}

func TestMigrateSkipsUnchangedPrivacySQL(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	reader, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := reader.Rollback(ctx); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if _, err = reader.Exec(ctx, "LOCK TABLE session_chunks IN ACCESS SHARE MODE"); err != nil {
		t.Fatal(err)
	}
	if err = s.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	// Even a readiness SELECT would block behind this lock.
	if _, err = reader.Exec(ctx, "LOCK TABLE session_chunks IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	if err = s.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
}

func migrationComment(t *testing.T, s Store) string {
	t.Helper()
	var comment string
	if err := s.pool.QueryRow(t.Context(), `SELECT coalesce(obj_description(
		'session_publication_targets(timestamptz,integer)'::regprocedure, 'pg_proc'), '')`).Scan(&comment); err != nil {
		t.Fatal(err)
	}
	return comment
}

func TestMigrateReplaysUnrecordedPrivacySQL(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	sql := schema + refreshSchema + purgeSchema + refusedStagingSchema + publicationSchema + publicationParkedSchema + purgeWaitSchema
	want := fmt.Sprintf("%x", sha256.Sum256([]byte(sql)))
	for _, marker := range []string{"NULL", "'old hash'"} {
		if _, err := s.pool.Exec(ctx, `DROP TRIGGER session_privacy_deleted ON sessions;
			COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS `+marker); err != nil {
			t.Fatal(err)
		}
		if err := s.Migrate(ctx); err != nil {
			t.Fatal(err)
		}
		if got := migrationComment(t, s); got != want {
			t.Fatalf("after %s: got %q, want %q", marker, got, want)
		}
		var restored bool
		if err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM pg_trigger
			WHERE tgrelid='sessions'::regclass AND tgname='session_privacy_deleted')`).Scan(&restored); err != nil || !restored {
			t.Fatalf("after %s: trigger restored=%t, err=%v", marker, restored, err)
		}
	}
}

func TestMigrateRestoresTheDeletionTrigger(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	for _, change := range []string{
		"DROP TRIGGER session_privacy_deleted ON sessions",
		"ALTER TABLE sessions DISABLE TRIGGER session_privacy_deleted",
		"ALTER TABLE sessions ENABLE REPLICA TRIGGER session_privacy_deleted",
	} {
		if _, err := s.pool.Exec(ctx, change); err != nil {
			t.Fatal(err)
		}
		if err := s.Migrate(ctx); err != nil {
			t.Fatal(err)
		}
		var active bool
		if err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM pg_trigger WHERE tgrelid='sessions'::regclass
			AND tgname='session_privacy_deleted' AND tgenabled='O')`).Scan(&active); err != nil || !active {
			t.Fatalf("after %s: active=%t, err=%v", change, active, err)
		}
	}
}

func TestMigrateRepairsMissingPrivacyColumn(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, "ALTER TABLE session_chunks DROP COLUMN staging_purge_at"); err != nil {
		t.Fatal(err)
	}
	if err := s.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := s.Ready(ctx); err != nil {
		t.Fatal(err)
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

func TestAccountErased(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	check := func(sql string, want bool) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
		if got, err := s.AccountErased(ctx, "owner"); err != nil || got != want {
			t.Fatalf("AccountErased = %t, %v, want %t", got, err, want)
		}
	}
	check(`INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO session_privacy_purges(uid) VALUES ('other')`, true)
	check(`INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s',1,2)`, false)
	check(`DELETE FROM sessions WHERE uid='owner'`, true)
	// Silent chunks have no parent session and must independently block completion.
	check(`INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state)
		VALUES ('owner','chunk',1,2,'silent')`, false)
	check(`DELETE FROM session_chunks WHERE uid='owner'`, true)
	check(`INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner',''),('owner','conv')`, false)
	check(`UPDATE session_privacy_purges SET finished_at=now() WHERE uid='owner' AND conversation_id=''`, false)
	check(`UPDATE session_privacy_purges SET finished_at=now() WHERE uid='owner'`, true)
}
