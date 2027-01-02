package main

import (
	"context"
	"crypto/sha256"
	"embed"
	"errors"
	"fmt"
	"io"
	"regexp"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type ledger struct {
	files          embed.FS
	lock           int64
	lookup, record string
}

// Privacy has no checksum ledger and replays functions. Leave it to migrate-only.
func installLedgers() []ledger {
	return []ledger{
		{queue.MigrationFiles(), queue.MigrationLock, "SELECT checksum FROM queue_schema WHERE version=$1", "INSERT INTO queue_schema(version, checksum) VALUES ($1,$2)"},
		{sessionstore.MigrationFiles(), sessionstore.MigrationLock, "SELECT checksum FROM schema_sessionstore WHERE name=$1", "INSERT INTO schema_sessionstore(name, checksum) VALUES ($1,$2)"},
	}
}

func installSchema(ctx context.Context, command string, lookup lookupEnv, out io.Writer) error {
	cfg, err := readConfig(lookup, true)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, 110*time.Second)
	defer cancel()
	pool, err := openPostgresPool(ctx, cfg.databaseURL)
	if err != nil {
		return errors.New("cannot open migration pool")
	}
	defer pool.Close()
	result := "current"
	err = pg.InTx(ctx, pool, func(tx pgx.Tx) error {
		apply := command == "migrate-additive"
		for _, l := range installLedgers() {
			pending, planErr := l.reconcile(ctx, tx, apply)
			if planErr != nil {
				return planErr
			}
			if pending {
				result = "pending"
			}
		}
		return nil
	})
	if err != nil {
		return errors.New("schema check or additive migration failed; inspect checksums and manual-only migrations")
	}
	_, err = fmt.Fprintln(out, result)
	return err
}

func migrationSatisfied(name, got, checksum string, err error) bool {
	// Optional manual-only migrations do not block workerd deploys before they are installed.
	if errors.Is(err, pgx.ErrNoRows) {
		return name == "029_owner_retry.sql" || name == "030_audio_age_cover.sql" || name == "031_cohere_route.sql" || name == "032_drop_session_audio_age.sql"
	}
	return err == nil && got == checksum
}

// The runtime account only plans. Recheck under the manual migrator's locks
// and commit both ledgers together, including their checksum receipts.
func (l ledger) reconcile(ctx context.Context, tx pgx.Tx, apply bool) (bool, error) {
	if apply {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock($1)", l.lock); err != nil {
			return false, err
		}
	}
	files, err := l.files.ReadDir("migrations")
	if err != nil {
		return false, err
	}
	pending := false
	for _, file := range files {
		name := file.Name()
		raw, readErr := l.files.ReadFile("migrations/" + name)
		if readErr != nil {
			return false, readErr
		}
		checksum := fmt.Sprintf("%x", sha256.Sum256(raw))
		var got string
		err = tx.QueryRow(ctx, l.lookup, name).Scan(&got)
		if migrationSatisfied(name, got, checksum, err) {
			continue
		}
		if !errors.Is(err, pgx.ErrNoRows) || manualOnly(name) || !additiveSQL(string(raw)) {
			return false, fmt.Errorf("manual migration required: %s", name)
		}
		pending = true
		if apply {
			if err = l.applyFile(ctx, tx, name, string(raw), checksum); err != nil {
				return false, err
			}
		}
	}
	return pending, nil
}

func (l ledger) applyFile(ctx context.Context, tx pgx.Tx, name, sql, checksum string) error {
	if err := pg.ApplyMigration(ctx, tx, sql); err != nil {
		return err
	}
	_, err := tx.Exec(ctx, l.record, name, checksum)
	return err
}

// Only nullable built-in columns qualify. Even an ordinary CREATE INDEX
// blocks writes while it builds, so it requires a reviewed manual migration.
// Reject unfamiliar quoting and comments instead of guessing where SQL ends.
func additiveSQL(sql string) bool {
	if strings.ContainsAny(sql, "$\\\"\x00") || strings.Contains(sql, "/*") {
		return false
	}
	literals := regexp.MustCompile(`'[^'\r\n]*'|--[^\r\n]*`)
	sql = literals.ReplaceAllStringFunc(sql, func(s string) string {
		if strings.HasPrefix(s, "--") {
			return " "
		}
		return "''"
	})
	if strings.Contains(strings.ReplaceAll(sql, "''", ""), "'") {
		return false
	}
	banned := regexp.MustCompile(`(?i)\b(drop|type|update|delete|truncate|rename|insert|merge|concurrently|commit|rollback|call|do|copy|execute|select)\b`)
	column := regexp.MustCompile(`(?i)^alter\s+table\s+\w+\s+add\s+(column\s+)?(if\s+not\s+exists\s+)?\w+\s+(text|boolean|bigint|integer|int|uuid|jsonb|bytea|timestamptz|date|double\s+precision)$`)
	found := false
	for statement := range strings.SplitSeq(sql, ";") {
		statement = strings.TrimSpace(statement)
		if statement == "" {
			continue
		}
		if banned.MatchString(statement) || !column.MatchString(statement) {
			return false
		}
		found = true
	}
	return found
}

// manualOnly permits these exact historical files in CI, never in an automatic install.
func manualOnly(name string) bool {
	switch name {
	case "001_queue.sql",
		"002_tenant_admission.sql",
		"003_erase_tenant.sql",
		"004_entitlement.sql",
		"005_timed_entitlement.sql",
		"006_guard_token_fence.sql",
		"001_session.sql",
		"002_upload_receipts.sql",
		"003_compute_reservation.sql",
		"004_upload_details.sql",
		"005_publication_custody.sql",
		"006_session_progress.sql",
		"007_authorized_expiry.sql",
		"008_engine_seal.sql",
		"009_session_record_kind.sql",
		"010_summary_retry.sql",
		"011_audio_reservations.sql",
		"012_claim_runnable_index.sql",
		"013_session_poll_indexes.sql",
		"014_soniox_staging.sql",
		"015_summary_cohort.sql",
		"018_record_retention.sql",
		"020_summary_cohort_deletions.sql",
		"023_speech_due.sql",
		"024_second_error.sql",
		"025_upload_lookup_fastupdate.sql",
		"026_audio_saver.sql",
		"027_cover_due.sql",
		"028_recording.sql", "029_owner_retry.sql", "030_audio_age_cover.sql", "031_cohere_route.sql",
		"032_drop_session_audio_age.sql":
		return true
	}
	return false
}
