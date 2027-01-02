package main

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestInstallMigrationLint(t *testing.T) {
	t.Parallel()
	for _, l := range installLedgers() {
		files, err := l.files.ReadDir("migrations")
		if err != nil {
			t.Fatal(err)
		}
		for _, file := range files {
			raw, err := l.files.ReadFile("migrations/" + file.Name())
			if err != nil {
				t.Fatal(err)
			}
			if !manualOnly(file.Name()) && !additiveSQL(string(raw)) {
				t.Errorf("%s must be additive or listed in manualOnly for migrate-only dispatch", file.Name())
			}
		}
	}
	const column = "ALTER TABLE t ADD COLUMN IF NOT EXISTS x text;"
	for _, sql := range []string{column, "-- drop old idea\n" + column, column + "ALTER TABLE t ADD y double precision;"} {
		if !additiveSQL(sql) {
			t.Errorf("refused %s", sql)
		}
	}
	for _, sql := range []string{
		"CREATE INDEX idx ON t (k);", "CREATE INDEX IF NOT EXISTS idx ON t USING btree (k);",
		"CREATE UNIQUE INDEX idx ON t(k)", "CREATE INDEX CONCURRENTLY i ON t(k)",
		"DROP TABLE t", "ALTER TABLE t DROP COLUMN k", "ALTER TABLE t ALTER COLUMN k TYPE text",
		"UPDATE t SET k=0", "DELETE FROM t", "TRUNCATE t", "ALTER TABLE t RENAME TO x",
		"ALTER TABLE t ADD COLUMN id serial", "ALTER TABLE t ADD COLUMN k text DEFAULT random()",
		"DO $$ BEGIN END $$", "COMMIT", "/* comment */ DELETE FROM t", "-- x\rDELETE FROM t",
	} {
		for _, file := range []string{sql, column + sql, sql + ";" + column} {
			if additiveSQL(file) {
				t.Errorf("accepted %s", file)
			}
		}
	}
}

func TestInstallSchema(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	url := pgtest.New(t)
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	lookup := func(key string) (string, bool) {
		if key == "DATABASE_URL" {
			return url, true
		}
		return "", false
	}
	runCommand := func(command, want string) {
		t.Helper()
		var buf bytes.Buffer
		runErr := installSchema(ctx, command, lookup, &buf)
		if want == "error" && runErr != nil {
			return
		}
		if runErr != nil || strings.TrimSpace(buf.String()) != want {
			t.Fatalf("%s: got %q %v, want %q", command, buf.String(), runErr, want)
		}
	}
	exec := func(sql string) {
		t.Helper()
		if _, execErr := pool.Exec(ctx, sql); execErr != nil {
			t.Fatal(execErr)
		}
	}
	runCommand("migration-plan", "error")
	store, err := queue.Open(ctx, url, queuetest.Policy(), nil, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	if err = migrateWorkerd(ctx, store, url, slog.New(slog.DiscardHandler)); err != nil {
		t.Fatal(err)
	}
	runCommand("migration-plan", "current")
	exec("DELETE FROM schema_sessionstore WHERE name='016_journal_generation.sql'; ALTER TABLE sessions DROP COLUMN journal_generation")
	runCommand("migration-plan", "pending")
	runCommand("migration-plan", "pending")
	runCommand("migrate-additive", "pending")
	runCommand("migration-plan", "current")
	runCommand("migrate-additive", "current")
	exec("UPDATE schema_sessionstore SET name='held' WHERE name='014_soniox_staging.sql'")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	exec("UPDATE schema_sessionstore SET name='014_soniox_staging.sql' WHERE name='held'")
	// A pending manual-only cohort migration never applies automatically.
	exec("UPDATE schema_sessionstore SET name='held' WHERE name='015_summary_cohort.sql'")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	exec("UPDATE schema_sessionstore SET name='015_summary_cohort.sql' WHERE name='held'")
	exec("UPDATE schema_sessionstore SET name='held' WHERE name='020_summary_cohort_deletions.sql'")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	exec("UPDATE schema_sessionstore SET name='020_summary_cohort_deletions.sql' WHERE name='held'")
	// A deployment that already has 020 must still install 018 manually.
	exec(`DELETE FROM schema_sessionstore WHERE name='018_record_retention.sql';
		DROP TABLE session_record_retention;
		ALTER TABLE session_chunks DROP COLUMN retention_generation, DROP COLUMN retention_ambiguous`)
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	if err = migrateWorkerd(ctx, store, url, slog.New(slog.DiscardHandler)); err != nil {
		t.Fatalf("manual installation of 018 after 020: %v", err)
	}
	runCommand("migration-plan", "current")
	sessions := sessionstore.New(pool, store)
	exec("UPDATE schema_sessionstore SET checksum=reverse(checksum) WHERE name='029_owner_retry.sql'")
	runCommand("migration-plan", "error")
	if sessions.Ready(ctx) == nil {
		t.Fatal("accepted changed retry migration")
	}
	exec("DELETE FROM schema_sessionstore WHERE name='029_owner_retry.sql'; DROP TABLE recording_retry_budget")
	runCommand("migration-plan", "current")
	runCommand("migrate-additive", "current")
	if err = sessions.Ready(ctx); err != nil || sessions.RetryInstalled(ctx) {
		t.Fatalf("retry must stay disabled without 029 while the session log is ready: %v", err)
	}
	if err = sessions.Migrate(ctx); err != nil || !sessions.RetryInstalled(ctx) {
		t.Fatalf("manual retry installation: %v", err)
	}
	exec("UPDATE schema_sessionstore SET checksum=reverse(checksum) WHERE name='030_audio_age_cover.sql'")
	runCommand("migration-plan", "error")
	if sessions.Ready(ctx) == nil {
		t.Fatal("accepted changed audio cover migration")
	}
	exec("DELETE FROM schema_sessionstore WHERE name='030_audio_age_cover.sql'; DROP INDEX session_audio_age_cover")
	runCommand("migration-plan", "current")
	runCommand("migrate-additive", "current")
	if err = sessions.Ready(ctx); err != nil {
		t.Fatalf("session log must stay ready without optional 030_audio_age_cover: %v", err)
	}
	if err = sessions.Migrate(ctx); err != nil {
		t.Fatalf("manual audio cover installation on empty table: %v", err)
	}
	exec("DELETE FROM schema_sessionstore WHERE name='031_cohere_route.sql'; DROP TABLE cohere_lane")
	runCommand("migration-plan", "current")
	runCommand("migrate-additive", "current")
	if err = sessions.Ready(ctx); err != nil || sessions.CohereInstalled(ctx) {
		t.Fatalf("the Cohere lane must stay closed without 031 while the session log is ready: %v", err)
	}
	if err = sessions.Migrate(ctx); err != nil || !sessions.CohereInstalled(ctx) {
		t.Fatalf("manual Cohere lane installation: %v", err)
	}
	exec("UPDATE schema_sessionstore SET checksum=reverse(checksum) WHERE name='028_recording.sql'")
	if sessions.Ready(ctx) == nil {
		t.Fatal("accepted changed recording migration")
	}
	exec("DELETE FROM schema_sessionstore WHERE name='028_recording.sql'; DROP TABLE recordings, recording_facts_applied")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	if err = sessions.Ready(ctx); err != nil {
		t.Fatal(err)
	}
	cfg := config{recordingShadow: true, allowanceColdline: true}
	configureRecording(ctx, cfg, sessions, nil, slog.New(slog.DiscardHandler))
	if sessions.RecordingFailure != nil {
		t.Fatal("enabled recording before installing 028")
	}
	if err = sessions.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	configureRecording(ctx, cfg, sessions, nil, slog.New(slog.DiscardHandler))
	if sessions.RecordingFailure == nil {
		t.Fatal("recording still disabled after installing 028")
	}
	// A later checksum failure must roll back the earlier pending column.
	exec("DELETE FROM schema_sessionstore WHERE name='016_journal_generation.sql'; ALTER TABLE sessions DROP COLUMN journal_generation")
	exec("UPDATE schema_sessionstore SET checksum=reverse(checksum) WHERE name='017_backfill_purge.sql'")
	runCommand("migrate-additive", "error")
	var absent bool
	if err = pool.QueryRow(ctx, `SELECT NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid='sessions'::regclass
		AND attname='journal_generation' AND NOT attisdropped)`).Scan(&absent); err != nil || !absent {
		t.Fatalf("partial migration committed: %v", err)
	}
	// Restore the ledger before testing an independently pending index.
	exec("UPDATE schema_sessionstore SET checksum=reverse(checksum) WHERE name='017_backfill_purge.sql'")
	runCommand("migrate-additive", "pending")
	exec("UPDATE schema_sessionstore SET name='held' WHERE name='011_audio_reservations.sql'")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	exec("UPDATE schema_sessionstore SET name='011_audio_reservations.sql' WHERE name='held'")
	exec("DELETE FROM schema_sessionstore WHERE name='007_authorized_expiry.sql'; DROP INDEX session_compute_authorized_expiry")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
	if err = pool.QueryRow(ctx, "SELECT to_regclass('session_compute_authorized_expiry') IS NULL").Scan(&absent); err != nil || !absent {
		t.Fatalf("automatic migration recreated a locking index: %v", err)
	}
}
