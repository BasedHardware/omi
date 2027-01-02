package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// cohortDeletionsSHA identifies the one fixed counter statement, including
// its final LF.
const cohortDeletionsSHA = "5c4de3bde8ab589bcb51dde9249d75c22d4c1c5e187b3dd309ed57bacad1d3bd"

func TestCohortStart(t *testing.T) {
	t.Parallel()
	start := time.Date(2026, 12, 18, 9, 0, 0, 123000000, time.UTC)
	now := start.Add(18 * time.Minute)
	for _, zone := range []string{"Z", "+00:00"} {
		args := []string{"2026-12-18T09:00:00.123" + zone}
		if got, err := cohortStart(args, now); err != nil || !got.Equal(start) {
			t.Fatalf("at boundary: %v, %v", got, err)
		}
		if _, err := cohortStart(args, now.Add(-time.Nanosecond)); err == nil {
			t.Fatal("accepted immature cohort")
		}
	}
	const valid = "2026-12-18T09:00:00Z"
	for _, args := range [][]string{nil, {valid, valid}, {"sensitive"}, {"2026-02-29T00:00:00Z"},
		{"2026-12-18T09:00:00+01:00"}, {"2026-12-18T09:00:00-00:00"}, {"2026-12-18T9:00:00Z"},
		{"2026-12-18T09:00:00,1Z"}, {"2026-12-18T09:00:00.0000001Z"}, {"9999-01-01T00:00:00Z"}} {
		err := runSummaryCohort(t.Context(), args, func(string) (string, bool) {
			t.Fatal("consulted database configuration before validating start")
			return "", false
		}, io.Discard)
		if err == nil || strings.Contains(err.Error(), "sensitive") {
			t.Fatalf("unexpected result: %v", err)
		}
	}
}

type cohortTrace struct{ statements []pgx.TraceQueryStartData }

func (tr *cohortTrace) TraceQueryStart(ctx context.Context, _ *pgx.Conn, data pgx.TraceQueryStartData) context.Context {
	tr.statements = append(tr.statements, data)
	return ctx
}

func (*cohortTrace) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

func TestCohortTransaction(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	_, _, pool, _ := openSessionHTTPTestStores(t)
	cfg := pool.Config().ConnConfig
	trace := &cohortTrace{}
	cfg.Tracer = trace
	conn, err := pgx.ConnectConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := conn.Close(ctx); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	start := time.Now().UTC().Add(-time.Hour)
	// The first call on pre-015 schema exercises rollback on query failure.
	// Run explicitly against an absent table even after 015 lands.
	for _, missing := range []bool{true, false} {
		if missing {
			if _, err = pool.Exec(ctx, "ALTER TABLE sessions RENAME TO unavailable"); err != nil {
				t.Fatal(err)
			}
		} else {
			if _, err = pool.Exec(ctx, "ALTER TABLE unavailable RENAME TO sessions"); err != nil {
				t.Fatal(err)
			}
			prepareCohort(t, pool)
		}
		trace.statements = nil
		_, err = sessionstore.ReadSummaryCohort(ctx, conn, start)
		if (err != nil) != missing || conn.PgConn().TxStatus() != 'I' {
			t.Fatalf("transaction result: %v", err)
		}
		// A failed cohort statement ends the transaction before the counter read.
		q := trace.statements
		last := 5
		if missing {
			last = 4
		}
		if len(q) != last || q[0].SQL != "begin isolation level repeatable read read only" ||
			q[1].SQL != "SET LOCAL statement_timeout = '30s'; SET LOCAL lock_timeout = '2s'" ||
			q[last-1].SQL != "rollback" || len(q[2].Args) != 1 || q[2].Args[0] != start {
			t.Fatal("expected bound reads in one timeout-bounded repeatable read read-only transaction ending in rollback")
		}
		// #29311 first dispatches excluding late rebuilds, including final LF.
		if fmt.Sprintf("%x", sha256.Sum256([]byte(q[2].SQL))) != "0bb03c8d5cd67870826e71dd1d83f380983cf3c4c65595c6eea61c94a91c9760" {
			t.Fatal("cohort SQL drift")
		}
		if !missing {
			if len(q[3].Args) != 1 || q[3].Args[0] != start ||
				fmt.Sprintf("%x", sha256.Sum256([]byte(q[3].SQL))) != cohortDeletionsSHA {
				t.Fatal("expected the fixed deletion counter read after the cohort statement")
			}
		}
	}
}

// Supply the reviewed columns if a checkout predates 015. Idempotent afterwards.
func prepareCohort(t *testing.T, pool *pgxpool.Pool) {
	t.Helper()
	if _, err := pool.Exec(t.Context(), `ALTER TABLE sessions
		ADD COLUMN IF NOT EXISTS summary_obligated_at timestamptz,
		ADD COLUMN IF NOT EXISTS summary_obligated_rev text,
		ADD COLUMN IF NOT EXISTS summary_delivered_at timestamptz,
		ADD COLUMN IF NOT EXISTS summary_disposition text,
		ADD COLUMN IF NOT EXISTS summary_attempts bigint,
		ADD COLUMN IF NOT EXISTS summary_committed_retries bigint`); err != nil {
		t.Fatal(err)
	}
}

func TestCohortReport(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	_, _, pool, _ := openSessionHTTPTestStores(t)
	prepareCohort(t, pool)
	start := time.Now().UTC().Truncate(time.Second).Add(-time.Hour)
	var out bytes.Buffer
	report := func() error {
		out.Reset()
		return runSummaryCohort(ctx, []string{start.Format(time.RFC3339)}, func(key string) (string, bool) {
			return pool.Config().ConnString(), key == "DATABASE_URL"
		}, &out)
	}
	if err := report(); err == nil || err.Error() != "cohort unknown" || out.Len() != 0 {
		t.Fatalf("empty report: %v %s", err, &out)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('private-owner')"); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,summary_obligated_at,
		summary_obligated_rev,summary_delivered_at,summary_disposition,summary_committed_retries)
		VALUES ('private-owner','private-session','private-conversation',1,2,$1,repeat('a',40),$1::timestamptz+interval '12 seconds','accepted',1),
		('private-owner','private-gap','private-other',1,2,$1,NULL,NULL,NULL,NULL)`, start); err != nil {
		t.Fatal(err)
	}
	// Nothing in the window was deleted, so the same-snapshot counter reads
	// zero and the command publishes the aggregate.
	if err := report(); err != nil {
		t.Fatal(err)
	}
	conn, err := pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	snapshot, err := sessionstore.ReadSummaryCohort(ctx, conn.Conn(), start)
	conn.Release()
	if err != nil || snapshot.DeletedObligations == nil || *snapshot.DeletedObligations != 0 {
		t.Fatalf("clean window: deleted=%v err=%v", snapshot.DeletedObligations, err)
	}
	// Check rejected writes separately so we decode the real command output below.
	deleted := int64(1)
	for _, evidence := range []*int64{&deleted, nil} {
		var rejected bytes.Buffer
		snapshot.DeletedObligations = evidence
		if err = writeSummaryCohort(&rejected, snapshot); err == nil || err.Error() != "cohort unknown" || rejected.Len() != 0 {
			t.Fatalf("unverified obligation: %v %s", err, &rejected)
		}
	}
	var rows []map[string]any
	if err = json.Unmarshal(out.Bytes(), &rows); err != nil || len(rows) != 2 || strings.Contains(out.String(), "private") {
		t.Fatalf("invalid output %s", &out)
	}
	for _, r := range rows {
		if r["deletion_check_passed"] != true {
			t.Fatal("missing deletion check evidence")
		}
		fields := strings.Fields("cutoff kind revision eligible on_time late pending terminal unobserved committed_attempts committed_retries delivery_seconds_p50_p90 deletion_check_passed")
		if len(r) != len(fields) {
			t.Fatal("unexpected columns")
		}
		for _, field := range fields {
			if _, ok := r[field]; !ok {
				t.Fatalf("missing %s", field)
			}
		}
	}
	if rows[0]["committed_attempts"] != 2.0 || rows[0]["committed_retries"] != 1.0 ||
		rows[0]["on_time"] != 1.0 || rows[0]["revision"] != strings.Repeat("a", 40) || fmt.Sprint(rows[0]["delivery_seconds_p50_p90"]) != "[12 12]" ||
		rows[1]["revision"] != nil || rows[1]["unobserved"] != 1.0 || rows[1]["delivery_seconds_p50_p90"] != nil {
		t.Fatal(rows)
	}
	// A direct delete in the window is counted, and one count voids the window.
	if _, err = pool.Exec(ctx, "DELETE FROM sessions WHERE uid='private-owner' AND session_id='private-session'"); err != nil {
		t.Fatal(err)
	}
	if err = report(); err == nil || err.Error() != "cohort unknown" || out.Len() != 0 {
		t.Fatalf("deleted obligation: %v %s", err, &out)
	}
	conn, err = pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	snapshot, err = sessionstore.ReadSummaryCohort(ctx, conn.Conn(), start)
	conn.Release()
	if err != nil || snapshot.DeletedObligations == nil || *snapshot.DeletedObligations != 1 || len(snapshot.Rows) != 1 {
		t.Fatalf("deleted obligation: deleted=%v rows=%d err=%v", snapshot.DeletedObligations, len(snapshot.Rows), err)
	}
	// A missing counter is missing coverage, never zero.
	if _, err = pool.Exec(ctx, "ALTER TABLE session_summary_deletions RENAME TO unavailable"); err != nil {
		t.Fatal(err)
	}
	if err = report(); err == nil || err.Error() != "cohort unavailable" || out.Len() != 0 {
		t.Fatalf("missing counter: %v %s", err, &out)
	}
	if _, err = pool.Exec(ctx, "ALTER TABLE unavailable RENAME TO session_summary_deletions"); err != nil {
		t.Fatal(err)
	}
	if _, err = pool.Exec(ctx, "UPDATE sessions SET summary_obligated_rev='private-text' WHERE summary_obligated_rev IS NULL"); err != nil {
		t.Fatal(err)
	}
	if err = report(); err == nil || err.Error() != "cohort unavailable" || out.Len() != 0 {
		t.Fatalf("unsafe revision: %v %s", err, &out)
	}
	lock, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := lock.Rollback(ctx); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if _, err = lock.Exec(ctx, "LOCK TABLE sessions IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	if err = report(); err == nil || err.Error() != "cohort timed out, stop without retry" || out.Len() != 0 {
		t.Fatalf("lock timeout: %v %s", err, &out)
	}
}

func TestCohortWithout015FailsClosed(t *testing.T) {
	t.Parallel()
	_, _, pool, _ := openSessionHTTPTestStores(t)
	// Exercise the missing-column path even once 015 ships.
	prepareCohort(t, pool)
	if _, err := pool.Exec(t.Context(), "ALTER TABLE sessions RENAME COLUMN summary_obligated_at TO unavailable"); err != nil {
		t.Fatal(err)
	}
	var out bytes.Buffer
	err := runSummaryCohort(t.Context(), []string{"2026-01-01T00:00:00Z"}, func(key string) (string, bool) {
		return pool.Config().ConnString(), key == "DATABASE_URL"
	}, &out)
	if err == nil || err.Error() != "cohort unavailable" || out.Len() != 0 {
		t.Fatalf("missing migration: %v %s", err, &out)
	}
}
