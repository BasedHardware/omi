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

const oldAudioAge = `CREATE INDEX session_audio_age ON session_chunks
	((CASE WHEN object_generation>1000000000000000 THEN to_timestamp(object_generation/1000000.0) ELSE received_at END))
	WHERE state='complete' AND result IS NOT NULL AND object_uri IS NOT NULL
	AND (audio_state IS NULL OR audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))`

// 032 never blocks a deploy, never builds or drops an index under load, and never leaves the
// saver without an age index.
func checkDropAudioAge(t *testing.T, pool *pgxpool.Pool, sessions *sessionstore.Store, runCommand func(string, string)) {
	t.Helper()
	ctx := t.Context()
	exec := func(sql string) {
		t.Helper()
		if _, err := pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	oldIndex := func(want bool) {
		t.Helper()
		var got bool
		if err := pool.QueryRow(ctx, "SELECT to_regclass('session_audio_age') IS NOT NULL").Scan(&got); err != nil || got != want {
			t.Fatalf("old index present: %t %v, want %t", got, err, want)
		}
	}
	refused := func(why string) {
		t.Helper()
		if err := sessions.Migrate(ctx); err == nil || !strings.Contains(err.Error(), why) {
			t.Fatalf("migrate = %v, want %q", err, why)
		}
		oldIndex(true)
	}
	oldIndex(false)
	exec("UPDATE schema_sessionstore SET checksum=reverse(checksum) WHERE name='032_drop_session_audio_age.sql'")
	runCommand("migration-plan", "error")
	if sessions.Ready(ctx) == nil {
		t.Fatal("accepted changed audio age migration")
	}
	exec("DELETE FROM schema_sessionstore WHERE name='032_drop_session_audio_age.sql'")
	exec(oldAudioAge)
	runCommand("migration-plan", "current")
	runCommand("migrate-additive", "current")
	if err := sessions.Ready(ctx); err != nil {
		t.Fatalf("session log must stay ready without optional 032: %v", err)
	}
	oldIndex(true)

	// Without a valid and ready replacement the old index stays, even on an empty table.
	const needsCover = "session_audio_age_cover must be valid"
	for _, column := range []string{"indisvalid", "indisready"} {
		exec("UPDATE pg_index SET " + column + "=false WHERE indexrelid='session_audio_age_cover'::regclass")
		refused(needsCover)
		exec("UPDATE pg_index SET " + column + "=true WHERE indexrelid='session_audio_age_cover'::regclass")
	}
	exec("ALTER INDEX session_audio_age_cover RENAME TO held_cover")
	refused(needsCover)
	exec("CREATE INDEX session_audio_age_cover ON sessions (uid)")
	refused(needsCover)
	exec("DROP INDEX session_audio_age_cover; ALTER INDEX held_cover RENAME TO session_audio_age_cover")

	// A populated table needs the concurrent drop first.
	exec(`INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO session_chunks(uid,chunk_key,state,capture_start_s,capture_end_s) VALUES ('owner','piece','silent',0,1)`)
	refused("drop session_audio_age concurrently before migrating")
	exec("DROP INDEX CONCURRENTLY IF EXISTS session_audio_age")
	if err := sessions.Migrate(ctx); err != nil {
		t.Fatalf("recording 032 after the concurrent drop: %v", err)
	}
	// An empty installation drops it itself.
	exec("DELETE FROM session_chunks; DELETE FROM schema_sessionstore WHERE name='032_drop_session_audio_age.sql'")
	exec(oldAudioAge)
	if err := sessions.Migrate(ctx); err != nil {
		t.Fatalf("manual installation of 032 on an empty table: %v", err)
	}
	oldIndex(false)
	runCommand("migration-plan", "current")
	exec("DELETE FROM queue_tenants WHERE uid='owner'")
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
	checkDropAudioAge(t, pool, sessions, runCommand)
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
