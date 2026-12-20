package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// cohortDeletionsSHA identifies the one fixed counter statement, including
// its final LF.
const cohortDeletionsSHA = "5c4de3bde8ab589bcb51dde9249d75c22d4c1c5e187b3dd309ed57bacad1d3bd"

func TestCohortStart(t *testing.T) {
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
		// #29311 @ 17dd5391d1d95aca4fec3a60b7c3035ec01ff409, including final LF.
		if fmt.Sprintf("%x", sha256.Sum256([]byte(q[2].SQL))) != "6fa264b08525f088d5ba7e1228cf1b86d988fdade8ab3b41781e3a5e276b029b" {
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
		summary_obligated_rev,summary_delivered_at,summary_attempts,summary_committed_retries)
		VALUES ('private-owner','private-session','private-conversation',1,2,$1,repeat('a',40),$1::timestamptz+interval '12 seconds',2,1),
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
		fields := strings.Fields("cutoff kind revision eligible on_time late pending terminal unobserved committed_attempts committed_retries delivery_seconds_p50_p90")
		if len(r) != len(fields) {
			t.Fatal("unexpected columns")
		}
		for _, field := range fields {
			if _, ok := r[field]; !ok {
				t.Fatalf("missing %s", field)
			}
		}
	}
	if rows[0]["on_time"] != 1.0 || rows[0]["revision"] != strings.Repeat("a", 40) || fmt.Sprint(rows[0]["delivery_seconds_p50_p90"]) != "[12 12]" ||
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

// A balanced snapshot cannot prove coverage. Exercise both ways a committed
// session can disappear, including a tenant cascade outside the purge worker.
// Each path must leave one counted deletion, which withholds the report.
func TestCohortErasureGap(t *testing.T) {
	for _, path := range []string{"conversation purge", "tenant cascade"} {
		t.Run(path, func(t *testing.T) {
			ctx := t.Context()
			_, privacy, pool, q := openSessionHTTPTestStores(t)
			prepareCohort(t, pool)
			start := time.Now().UTC().Truncate(time.Second).Add(-time.Hour)
			if _, err := pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('keep'), ('erase')"); err != nil {
				t.Fatal(err)
			}
			tag, seedErr := pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,
				summary_obligated_at,summary_obligated_rev,summary_delivered_at)
				VALUES ('keep','s','c',1,2,$1,repeat('a',40),$1::timestamptz + interval '12 seconds'),
				       ('erase','s','c',1,2,$1,repeat('a',40),NULL)`, start)
			if seedErr != nil || tag.RowsAffected() != 2 {
				t.Fatalf("seed two obligations: %v", seedErr)
			}
			if path == "conversation purge" {
				if err := privacy.EnqueueConversation(ctx, "erase", "c"); err != nil {
					t.Fatal(err)
				}
				// First fence the session, then finish the chunk-free purge.
				for range 2 {
					if worked, err := privacy.Purge(ctx, nil, nil); err != nil || !worked {
						t.Fatalf("purge: worked=%v err=%v", worked, err)
					}
				}
			} else if err := q.EraseQueue(ctx, "erase"); err != nil {
				t.Fatal(err)
			}
			if age, err := privacy.OldestPendingAge(ctx); err != nil || age != 0 {
				t.Fatalf("pending age=%v err=%v", age, err)
			}
			conn, err := pool.Acquire(ctx)
			if err != nil {
				t.Fatal(err)
			}
			snapshot, err := sessionstore.ReadSummaryCohort(ctx, conn.Conn(), start)
			conn.Release()
			rows := snapshot.Rows
			if err != nil || len(rows) != 1 || snapshot.DeletedObligations == nil || *snapshot.DeletedObligations != 1 {
				t.Fatalf("surviving groups=%d deleted=%v err=%v", len(rows), snapshot.DeletedObligations, err)
			}
			// The trigger kept one identifier-free row: the deleted obligation's minute.
			var bucket time.Time
			var n int64
			if err = pool.QueryRow(ctx, "SELECT bucket_minute, n FROM session_summary_deletions").Scan(&bucket, &n); err != nil ||
				n != 1 || !bucket.Equal(start.Truncate(time.Minute)) {
				t.Fatalf("counter row=%s n=%d err=%v", bucket, n, err)
			}
			r := rows[0]
			if r.Eligible != 1 || r.OnTime != 1 || r.Late+r.Pending+r.Terminal+r.Unobserved != 0 {
				t.Fatalf("expected only the on-time survivor, got %+v", r)
			}
			var out bytes.Buffer
			err = runSummaryCohort(ctx, []string{start.Format(time.RFC3339)}, func(key string) (string, bool) {
				return pool.Config().ConnString(), key == "DATABASE_URL"
			}, &out)
			if err == nil || err.Error() != "cohort unknown" || out.Len() != 0 {
				t.Fatalf("purged cohort: %v %s", err, &out)
			}
		})
	}
}

// cohortDeleteOnRead commits a window deletion from another connection after
// the cohort statement and before the counter read.
type cohortDeleteOnRead struct {
	pool *pgxpool.Pool
	once sync.Once
	err  error
}

func (d *cohortDeleteOnRead) TraceQueryStart(ctx context.Context, _ *pgx.Conn, data pgx.TraceQueryStartData) context.Context {
	if strings.Contains(data.SQL, "FROM session_summary_deletions") {
		d.once.Do(func() {
			_, d.err = d.pool.Exec(ctx, "DELETE FROM sessions WHERE uid='snapshot-owner' AND session_id='gone'")
		})
	}
	return ctx
}

func (*cohortDeleteOnRead) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

// Both reads share one REPEATABLE READ snapshot. A deletion that commits
// between them is invisible to the counter and to the rows alike; the next
// read sees both.
func TestCohortDeletionSnapshot(t *testing.T) {
	ctx := t.Context()
	_, _, pool, _ := openSessionHTTPTestStores(t)
	start := time.Now().UTC().Truncate(time.Minute).Add(-time.Hour)
	if _, err := pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('snapshot-owner')"); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,summary_obligated_at)
		VALUES ('snapshot-owner','gone','c-gone',1,2,$1::timestamptz + interval '1 minute'),
		('snapshot-owner','kept','c-kept',1,2,$1::timestamptz + interval '2 minutes')`, start); err != nil {
		t.Fatal(err)
	}
	hook := &cohortDeleteOnRead{pool: pool}
	cfg := pool.Config().ConnConfig.Copy()
	cfg.Tracer = hook
	conn, err := pgx.ConnectConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := conn.Close(ctx); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	snapshot, err := sessionstore.ReadSummaryCohort(ctx, conn, start)
	if err != nil || hook.err != nil || len(snapshot.Rows) != 1 || snapshot.Rows[0].Eligible != 2 ||
		snapshot.DeletedObligations == nil || *snapshot.DeletedObligations != 0 {
		t.Fatalf("mid-read deletion: deleted=%v rows=%+v hook=%v err=%v", snapshot.DeletedObligations, snapshot.Rows, hook.err, err)
	}
	snapshot, err = sessionstore.ReadSummaryCohort(ctx, conn, start)
	if err != nil || len(snapshot.Rows) != 1 || snapshot.Rows[0].Eligible != 1 ||
		snapshot.DeletedObligations == nil || *snapshot.DeletedObligations != 1 {
		t.Fatalf("after deletion: deleted=%v rows=%+v err=%v", snapshot.DeletedObligations, snapshot.Rows, err)
	}
}

// Migration 020 buckets every deleted session by its own obligation minute:
// summary_obligated_at, else the unstamped expression the cohort query uses.
// One statement is one upsert per bucket, and a later statement adds to the
// bucket. The reader sums each bucket that intersects the window, so a start
// inside a minute over-counts and never under-counts.
func TestCohortDeletionCounter(t *testing.T) {
	ctx := t.Context()
	_, _, pool, _ := openSessionHTTPTestStores(t)
	m := time.Now().UTC().Truncate(time.Minute).Add(-2 * time.Hour)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("INSERT INTO queue_tenants(uid) VALUES ('counter')")
	exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,kind,finish,
		summary_obligated_at,finished_at,last_chunk_at) VALUES
		('counter','stamped','c1',1,2,'external_upload',NULL,$1::timestamptz,NULL,$1::timestamptz),
		('counter','unstamped','c2',1,2,'external_upload',NULL,NULL,NULL,$1::timestamptz + interval '30 seconds'),
		('counter','finished','c3',1,2,'native_record','{}'::jsonb,NULL,$1::timestamptz + interval '14 minutes 59 seconds',$1::timestamptz + interval '14 minutes'),
		('counter','after','c4',1,2,'external_upload',NULL,$1::timestamptz + interval '15 minutes',NULL,$1::timestamptz),
		('counter','before','c5',1,2,'external_upload',NULL,$1::timestamptz - interval '1 second',NULL,$1::timestamptz),
		('counter','again','c6',1,2,'external_upload',NULL,$1::timestamptz,NULL,$1::timestamptz)`, m)
	// Five rows in one statement: one firing, one upsert per bucket.
	exec("DELETE FROM sessions WHERE uid='counter' AND session_id<>'again'")
	// A second statement over an existing bucket takes the update path.
	exec("DELETE FROM sessions WHERE uid='counter' AND session_id='again'")
	type bucketCount struct {
		Bucket time.Time
		N      int64
	}
	rows, err := pool.Query(ctx, "SELECT bucket_minute, n FROM session_summary_deletions ORDER BY 1")
	if err != nil {
		t.Fatal(err)
	}
	got, err := pgx.CollectRows(rows, pgx.RowToStructByPos[bucketCount])
	want := []bucketCount{
		{m.Add(-time.Minute), 1}, {m, 2}, {m.Add(10 * time.Minute), 1}, {m.Add(14 * time.Minute), 1}, {m.Add(15 * time.Minute), 1},
	}
	if err != nil || len(got) != len(want) {
		t.Fatalf("counter rows=%+v err=%v", got, err)
	}
	for i := range want {
		if got[i].N != want[i].N || !got[i].Bucket.Equal(want[i].Bucket) {
			t.Fatalf("counter row %d = %+v, want %+v", i, got[i], want[i])
		}
	}
	conn, err := pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	deleted := func(start time.Time) int64 {
		t.Helper()
		snapshot, readErr := sessionstore.ReadSummaryCohort(ctx, conn.Conn(), start)
		if readErr != nil || snapshot.DeletedObligations == nil {
			t.Fatalf("counter read at %s: %v %v", start, snapshot.DeletedObligations, readErr)
		}
		return *snapshot.DeletedObligations
	}
	// A minute-aligned start sums exactly [S, S + 15 minutes).
	if n := deleted(m); n != 4 {
		t.Fatalf("aligned start counted %d", n)
	}
	// A start inside a minute adds the rest of that bucket.
	if n := deleted(m.Add(-30 * time.Second)); n != 5 {
		t.Fatalf("start before the minute counted %d", n)
	}
	// A bucket that begins before S + 15 minutes is still covered.
	if n := deleted(m.Add(time.Second)); n != 5 {
		t.Fatalf("start after the minute counted %d", n)
	}
	conn.Release()
	// Without the counter the read fails, which the command reports as unavailable.
	exec("DROP TABLE session_summary_deletions")
	conn, err = pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	_, err = sessionstore.ReadSummaryCohort(ctx, conn.Conn(), m)
	conn.Release()
	if err == nil {
		t.Fatal("read a window without its counter")
	}
}

// The migration refuses before any DDL when 015's column is absent, so a
// delete never fails at execution time. Its documented rollback and a
// re-application both work.
func TestCohortDeletionMigration(t *testing.T) {
	ctx := t.Context()
	_, _, pool, _ := openSessionHTTPTestStores(t)
	file, err := sessionstore.MigrationFiles().ReadFile("migrations/020_summary_cohort_deletions.sql")
	if err != nil {
		t.Fatal(err)
	}
	apply := func() error {
		return pg.InTx(ctx, pool, func(tx pgx.Tx) error { return pg.ApplyMigration(ctx, tx, string(file)) })
	}
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, execErr := pool.Exec(ctx, sql, args...); execErr != nil {
			t.Fatal(execErr)
		}
	}
	// Rollback from the migration header, after the reader is reverted.
	exec("DROP TRIGGER sessions_summary_deletions_count ON sessions; DROP TABLE session_summary_deletions; DROP FUNCTION count_session_summary_deletions()")
	exec("ALTER TABLE sessions RENAME COLUMN summary_obligated_at TO unavailable")
	err = apply()
	var present bool
	if err == nil || !strings.Contains(err.Error(), "requires 015_summary_cohort.sql") ||
		pool.QueryRow(ctx, "SELECT to_regclass('session_summary_deletions') IS NOT NULL").Scan(&present) != nil || present {
		t.Fatalf("guard: table present=%v err=%v", present, err)
	}
	exec("ALTER TABLE sessions RENAME COLUMN unavailable TO summary_obligated_at")
	if err = apply(); err != nil {
		t.Fatalf("re-apply: %v", err)
	}
	exec("INSERT INTO queue_tenants(uid) VALUES ('reapply')")
	exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,summary_obligated_at)
		VALUES ('reapply','s','c',1,2,$1::timestamptz)`, time.Now().UTC().Add(-time.Hour))
	exec("DELETE FROM sessions WHERE uid='reapply'")
	var n int64
	if err := pool.QueryRow(ctx, "SELECT coalesce(sum(n), 0) FROM session_summary_deletions").Scan(&n); err != nil || n != 1 {
		t.Fatalf("re-applied counter n=%d err=%v", n, err)
	}
}

// The trigger sits on the account-deletion path. A delete whose upsert waits
// on another transaction's counter row must still succeed and be counted.
// The purge worker and the tenant cascade both run READ COMMITTED.
func TestCohortDeletionNeverFailsPurge(t *testing.T) {
	ctx := t.Context()
	_, privacy, pool, q := openSessionHTTPTestStores(t)
	m := time.Now().UTC().Truncate(time.Minute).Add(-time.Hour)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("INSERT INTO queue_tenants(uid) VALUES ('holder'), ('eraser'), ('purger')")
	exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,summary_obligated_at) VALUES
		('holder','h1','c1',1,2,$1::timestamptz + interval '10 minutes'),
		('holder','h2','c2',1,2,$1::timestamptz),
		('eraser','e1','c3',1,2,$1::timestamptz + interval '10 minutes'),
		('purger','p1','c4',1,2,$1::timestamptz),
		('purger','p2','c5',1,2,$1::timestamptz + interval '10 minutes')`, m)
	for _, conversation := range []string{"c4", "c5"} {
		if err := privacy.EnqueueConversation(ctx, "purger", conversation); err != nil {
			t.Fatal(err)
		}
	}
	// An open transaction holds both counter rows before either path deletes.
	holder, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := holder.Rollback(ctx); rollbackErr != nil && !errors.Is(rollbackErr, pgx.ErrTxClosed) {
			t.Error(rollbackErr)
		}
	}()
	if _, err = holder.Exec(ctx, "DELETE FROM sessions WHERE uid='holder'"); err != nil {
		t.Fatal(err)
	}
	type outcome struct {
		name string
		err  error
	}
	runCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	results := make(chan outcome, 2)
	go func() {
		results <- outcome{"tenant cascade", q.EraseQueue(runCtx, "eraser")}
	}()
	go func() {
		var purgeErr error
		// Each conversation is fenced, then finished: four purges, then none due.
		for range 6 {
			var worked bool
			worked, purgeErr = privacy.Purge(runCtx, nil, nil)
			if purgeErr != nil || !worked {
				break
			}
		}
		if purgeErr == nil {
			var age time.Duration
			if age, purgeErr = privacy.OldestPendingAge(runCtx); purgeErr == nil && age != 0 {
				purgeErr = fmt.Errorf("purge pending for %s", age)
			}
		}
		results <- outcome{"conversation purge", purgeErr}
	}()
	// Both deletes must be waiting on the counter rows the holder has locked.
	deadline := time.Now().Add(10 * time.Second)
	for {
		var waiting int
		if err = pool.QueryRow(ctx, "SELECT count(*) FROM pg_locks WHERE NOT granted").Scan(&waiting); err != nil {
			t.Fatal(err)
		}
		if waiting >= 2 {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("deletes waiting on the counter: %d", waiting)
		}
		time.Sleep(20 * time.Millisecond)
	}
	if err = holder.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		select {
		case result := <-results:
			if result.err != nil {
				t.Fatalf("%s: %v", result.name, result.err)
			}
		case <-time.After(10 * time.Second):
			t.Fatal("a delete stayed blocked after the holder committed")
		}
	}
	for bucket, want := range map[time.Time]int64{m: 2, m.Add(10 * time.Minute): 3} {
		var n int64
		if err := pool.QueryRow(ctx, "SELECT n FROM session_summary_deletions WHERE bucket_minute=$1", bucket).Scan(&n); err != nil || n != want {
			t.Fatalf("bucket %s: n=%d want %d err=%v", bucket, n, want, err)
		}
	}
	var remaining int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM sessions").Scan(&remaining); err != nil || remaining != 0 {
		t.Fatalf("sessions left=%d err=%v", remaining, err)
	}
}
