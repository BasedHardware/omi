package main

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestInstallMigrationLint(t *testing.T) {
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
	const index = "CREATE INDEX idx ON t (k);"
	for _, sql := range []string{index, "-- drop old idea\nALTER TABLE t ADD COLUMN IF NOT EXISTS x text;", index + index} {
		if !additiveSQL(sql) {
			t.Errorf("refused %s", sql)
		}
	}
	for _, sql := range []string{"DROP TABLE t", "ALTER TABLE t DROP COLUMN k", "ALTER TABLE t ALTER COLUMN k TYPE text", "UPDATE t SET k=0", "DELETE FROM t", "TRUNCATE t", "ALTER TABLE t RENAME TO x", "ALTER TABLE t ADD COLUMN id serial", "ALTER TABLE t ADD COLUMN k text DEFAULT random()", "CREATE INDEX CONCURRENTLY i ON t(k)", "DO $$ BEGIN END $$", "COMMIT", "/* comment */ DELETE FROM t", "-- x\rDELETE FROM t"} {
		if additiveSQL(index + sql) {
			t.Errorf("accepted %s", sql)
		}
	}
}

func TestInstallSchema(t *testing.T) {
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
	exec("DELETE FROM schema_sessionstore WHERE name='012_claim_runnable_index.sql'; DROP INDEX session_claim_priority,session_claim_lane,session_claim_attempts")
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
	// A later checksum failure must roll back the earlier pending index.
	exec("DELETE FROM schema_sessionstore WHERE name='007_authorized_expiry.sql'; DROP INDEX session_compute_authorized_expiry")
	exec("UPDATE schema_sessionstore SET checksum='changed' WHERE name='012_claim_runnable_index.sql'")
	runCommand("migrate-additive", "error")
	var absent bool
	if err = pool.QueryRow(ctx, "SELECT to_regclass('session_compute_authorized_expiry') IS NULL").Scan(&absent); err != nil || !absent {
		t.Fatalf("partial migration committed: %v", err)
	}
	exec("DELETE FROM schema_sessionstore WHERE name='011_audio_reservations.sql'")
	runCommand("migration-plan", "error")
	runCommand("migrate-additive", "error")
}
