package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// A balanced snapshot cannot prove coverage. Exercise both ways a committed
// session can disappear, including a tenant cascade outside the purge worker.
// Each path must leave one counted deletion, which withholds the report.
func TestCohortErasureGap(t *testing.T) {
	t.Parallel()
	for _, path := range []string{"conversation purge", "tenant cascade"} {
		t.Run(path, func(t *testing.T) {
			t.Parallel()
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
					if worked, err := privacy.Purge(ctx, sessionprivacy.Eraser{Begin: noHold}); err != nil || !worked {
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
	t.Parallel()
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
	t.Parallel()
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
	t.Parallel()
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
			worked, purgeErr = privacy.Purge(runCtx, sessionprivacy.Eraser{Begin: noHold})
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
