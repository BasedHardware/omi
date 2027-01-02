package sessionstore

import (
	"errors"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSummaryCohortSurvivesReopenAndRestart(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	s.SummaryRevision = "first"
	closed := time.Now().UTC().Truncate(time.Second).Add(-time.Minute)
	if _, err := s.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1)", recordOwner); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,last_chunk_at,revision,flushed)
		VALUES ($1,'sid','cid',100,101,$2,1,1)`, recordOwner, closed.Add(-10*time.Minute)); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,metadata)
		VALUES ($1,'first','sid',100,101,'complete','{}')`, recordOwner); err != nil {
		t.Fatal(err)
	}
	// Reopen before the poll and then settle the new chunk. The original
	// interval must survive even though last_chunk_at moved.
	rows, err := admitRecord(t, s, q, session.UploadDetails{Files: 1, Lane: "fresh"}, recordChunk(102, "late", ""))
	if err != nil || rows[0].SessionID != "sid" {
		t.Fatalf("admit: %v %v", rows, err)
	}
	if _, err = s.pool.Exec(ctx, "UPDATE session_chunks SET state='complete'"); err != nil {
		t.Fatal(err)
	}
	s = New(s.pool, q)
	s.SummaryRevision = "next"
	now := time.Now().Add(time.Hour)
	dispatch := func(d session.SummaryDisposition) error {
		return q.Tenant(ctx, recordOwner, func(scope *queue.Scope) error {
			return s.Summarize(ctx, scope.Admitting(), SummaryTarget{UID: recordOwner, ID: "sid", Revision: 1}, now, summaryResult{disposition: d})
		})
	}
	// A deferred constraint fails at COMMIT, after the retry update.
	if _, err = s.pool.Exec(ctx, `CREATE FUNCTION reject_marker() RETURNS trigger LANGUAGE plpgsql AS $$
	BEGIN RAISE EXCEPTION 'forced commit failure'; END $$;
	CREATE CONSTRAINT TRIGGER reject_marker AFTER UPDATE ON sessions DEFERRABLE INITIALLY DEFERRED
	FOR EACH ROW WHEN (NEW.summary_retry_at IS NOT NULL) EXECUTE FUNCTION reject_marker()`); err != nil {
		t.Fatal(err)
	}
	if err = dispatch(session.SummaryDeferred); err == nil {
		t.Fatal("commit unexpectedly succeeded")
	}
	if _, err = s.pool.Exec(ctx, "DROP TRIGGER reject_marker ON sessions"); err != nil {
		t.Fatal(err)
	}
	if err = dispatch(session.SummaryDeferred); err != nil {
		t.Fatal(err)
	}
	now = now.Add(summaryBackoff)
	if err = dispatch(session.SummaryAccepted); err != nil {
		t.Fatal(err)
	}
	for i, at := range []time.Time{closed.Add(time.Second), closed.Add(2 * time.Second)} {
		err = q.Tenant(ctx, recordOwner, func(scope *queue.Scope) error {
			recorded, writeErr := s.RecordSummaryDelivery(ctx, scope.Admitting(), "sid", "cid", at)
			if recorded != (i == 0) {
				t.Errorf("delivery %d: recorded=%v", i, recorded)
			}
			return writeErr
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	var ok bool
	err = s.pool.QueryRow(ctx, `SELECT summary_obligated_at=$1 AND summary_obligated_rev='first'
		AND summary_attempts IS NULL AND summary_committed_retries=1 AND summary_retry_at IS NULL
		AND summary_disposition='accepted' AND summary_delivered_at=$2 FROM sessions`, closed, closed.Add(time.Second)).Scan(&ok)
	if err != nil || !ok {
		t.Fatalf("immutable close, attempts or delivery: %v %v", ok, err)
	}
}

func TestSummaryCohortLeavesLateBudgetIntact(t *testing.T) {
	t.Parallel()
	b := newLateBench(t)
	b.s.SummaryRevision = "first"
	b.exec("UPDATE sessions SET summary_at=NULL")
	b.out.disposition = session.SummaryDeferred
	b.poll(b.now)
	b.out.disposition = session.SummaryAccepted
	b.poll(b.now.Add(summaryBackoff))
	if got := b.state(); got.late != 0 || !got.asked {
		t.Fatalf("first retry spent late budget: %+v", got)
	}
	b.words("late", 2)
	b.publish(b.now, nil)
	b.out.disposition = session.SummaryDeferred
	b.poll(b.now.Add(time.Hour))
	if got := b.state(); got.mark != "reopened" || got.late != 0 || got.asked {
		t.Fatalf("late retry lost reopen: %+v", got)
	}
	b.out.disposition = session.SummaryAccepted
	b.poll(b.now.Add(2 * time.Hour))
	if got := b.state(); got.late != 1 || !got.asked {
		t.Fatalf("late request: %+v", got)
	}
	rows, err := b.s.pool.Query(t.Context(), cohortSQL, b.now.Add(-3*24*time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	r, err := pgx.CollectExactlyOneRow(rows, pgx.RowToStructByPos[CohortRow])
	if err != nil || r.Eligible != 1 || r.Unobserved != 1 || r.CommittedAttempts != 2 || r.CommittedRetries != 1 {
		t.Fatalf("rebuild changed first cohort: %+v %v", r, err)
	}
}

func TestSummaryCohortReadback(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	query, err := os.ReadFile("summary_cohort.sql")
	if err != nil {
		t.Fatal(err)
	}
	start := time.Now().UTC().Truncate(time.Second).Add(-20 * time.Minute)
	if _, err = s.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('owner')"); err != nil {
		t.Fatal(err)
	}
	_, err = s.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,
		revision,flushed,last_chunk_at,summary_obligated_at,summary_obligated_rev,summary_delivered_at,
		summary_disposition,summary_at,summary_retry_at,summary_attempts,summary_committed_retries)
	SELECT 'owner',id,id,1,2,1,1, $1::timestamptz + (offset_s-600)*interval '1 second',
		CASE WHEN rev IS NOT NULL THEN $1::timestamptz + offset_s*interval '1 second' END, rev,
		$1::timestamptz + (offset_s+latency)*interval '1 second', state,
		CASE WHEN state<>'deferred' THEN $1::timestamptz + offset_s*interval '1 second' END,
		CASE WHEN state='deferred' THEN now() END, NULL,retries
	FROM (VALUES
	    ('old','one',-60,120,'accepted',0),
	    ('new','one',840,181,'accepted',1),
	    ('edge','one',0,180,'accepted',0),
	    ('open','one',1,NULL,'deferred',1),
	    ('stop','one',2,NULL,'parked',0),
	    ('miss','one',3,NULL,'accepted',0),
	    ('end','one',900,1,'accepted',0),
	    ('other','two',4,1,'accepted',0),
	    ('unstamped',NULL,5,NULL,NULL,0)
	) AS fixture(id,rev,offset_s,latency,state,retries)`, start)
	if err != nil {
		t.Fatal(err)
	}
	tx, err := s.pool.BeginTx(ctx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := tx.Rollback(ctx); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if err = tx.QueryRow(ctx, string(query), time.Now()).Scan(); !errors.Is(err, pgx.ErrNoRows) {
		t.Fatalf("immature window: %v", err)
	}
	rows, err := tx.Query(ctx, string(query), start)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	want := map[string][8]int{"one": {5, 1, 1, 1, 1, 1, 6, 2}, "two": {1, 1, 0, 0, 0, 0, 1, 0}, "": {1, 0, 0, 0, 0, 1, 0, 0}}
	var cutoff time.Time
	for rows.Next() {
		var rev *string
		var kind string
		var at time.Time
		var counts [8]int
		var latencies []float64
		err = rows.Scan(&at, &kind, &rev, &counts[0], &counts[1], &counts[2], &counts[3], &counts[4], &counts[5], &counts[6], &counts[7], &latencies)
		if err != nil {
			t.Fatal(err)
		}
		key := ""
		if rev != nil {
			key = *rev
		}
		if counts != want[key] || kind != "external_upload" || (!cutoff.IsZero() && !cutoff.Equal(at)) {
			t.Fatalf("%s: %v at %v", key, counts, at)
		}
		if key == "one" && (len(latencies) != 2 || latencies[0] != 180.5) {
			t.Fatalf("delivery-time leakage: %v", latencies)
		}
		cutoff = at
		delete(want, key)
	}
	if rows.Err() != nil || len(want) != 0 {
		t.Fatalf("missing %v: %v", want, rows.Err())
	}
}

func TestSummaryCohortFinishReplacement(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	s.SummaryRevision = "first"
	chunk := recordChunk(101, "native", "recording")
	finish := session.Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: 1764000000}
	details := session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord,
		RecordRanges: []session.RecordRange{{Start: 100, End: 400, Revision: 1}}, Finish: &finish}
	if _, err := admitRecord(t, s, q, details, chunk); err != nil {
		t.Fatal(err)
	}
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete';
		UPDATE sessions SET revision=1,flushed=1,conversation_id='recording',finished_at=now()`); err != nil {
		t.Fatal(err)
	}
	// A stale poll cannot stamp a newer revision even with current permission.
	target := SummaryTarget{UID: recordOwner}
	if err := s.pool.QueryRow(ctx, "SELECT session_id,generation FROM sessions JOIN session_record_retention USING(uid,conversation_id)").Scan(&target.ID, &target.Generation); err != nil {
		t.Fatal(err)
	}
	if err := s.stampObligation(ctx, target, time.Now()); err != nil {
		t.Fatal(err)
	}
	var unstamped bool
	if err := s.pool.QueryRow(ctx, "SELECT summary_obligated_at IS NULL FROM sessions").Scan(&unstamped); err != nil || !unstamped {
		t.Fatalf("stale poll stamped obligation: %v", err)
	}
	finish.Revision++
	if _, err := admitRecord(t, s, q, details, chunk); err != nil {
		t.Fatal(err)
	}
	var ok bool
	if err := s.pool.QueryRow(ctx, `SELECT finished_at IS NULL AND summary_obligated_at IS NOT NULL
		AND summary_obligated_rev='first' FROM sessions`).Scan(&ok); err != nil || !ok {
		t.Fatalf("replacement lost original close: %v", err)
	}
}
