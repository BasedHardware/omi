package shadowsink_test

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/shadowsink"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const owner = "owner"

func fixedTime() time.Time { return time.Date(2026, 12, 4, 0, 0, 0, 0, time.UTC) }

func fixture(t *testing.T) (*pgxpool.Pool, *queue.Store, *shadowsink.Sink) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), batchunit.Declaration(shadowsink.Causes()...))
	pool, err := pgxpool.New(t.Context(), h.URL)
	must(t, err)
	t.Cleanup(pool.Close)
	sink := shadowsink.New(pool, clock.Fixed{T: fixedTime()})
	must(t, sink.Migrate(t.Context()))
	return pool, h.Store, sink
}

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func TestPutKeepsFirstReceiptAndDigestAndRejectsAnotherOperation(t *testing.T) {
	t.Parallel()
	pool, _, sink := fixture(t)
	ctx := t.Context()
	g := queue.GuardedForTest(t, owner, "job")
	req := batchunit.Request{Owner: owner, UnitID: "unit", Operation: "first"}
	const text = "test content that must remain out of Postgres"
	first, err := sink.Put(ctx, g, req, batchunit.Transcript{Text: text})
	must(t, err)
	replay, err := sink.Put(ctx, g, req, batchunit.Transcript{Text: "changed input"})
	must(t, err)
	if replay != first || first.Operation != req.Operation || first.Result == "" {
		t.Fatalf("receipts: first=%+v replay=%+v", first, replay)
	}

	req.Operation = "different"
	_, err = sink.Put(ctx, g, req, batchunit.Transcript{Text: "changed input"})
	if outcome := queue.FromError(err, "fallback"); outcome != queue.Fail(shadowsink.CauseResultConflict) {
		t.Fatalf("different operation returned %v", err)
	}
	var got []byte
	var operation string
	must(t, pool.QueryRow(ctx, "SELECT result_digest, operation FROM shadow_go_decisions").Scan(&got, &operation))
	want := sha256.Sum256([]byte(text))
	if !bytes.Equal(got, want[:]) || operation != first.Operation {
		t.Fatalf("replay or conflict changed the first result: digest=%x, operation=%q", got, operation)
	}
}

func TestQueueEraseCascadesAndRefusesLateSinkWrites(t *testing.T) {
	t.Parallel()
	pool, store, sink := fixture(t)
	ctx := t.Context()
	seed(t, store, sink, owner)
	seed(t, store, sink, "other")
	// Model capabilities whose outer sessions died while remote writes were still in flight.
	g := queue.GuardedForTest(t, owner, "job")
	a := queue.AdmittingForTest(t, owner)
	req := batchunit.Request{Owner: owner, UnitID: "another-unit", Operation: "late"}
	must(t, store.Erase(ctx, owner, func() error {
		bounded, cancel := context.WithTimeout(ctx, time.Second)
		defer cancel()
		_, err := sink.Put(bounded, g, req, batchunit.Transcript{Text: "during erase"})
		if bounded.Err() != nil || queue.FromError(err, "fallback") != queue.Retry(shadowsink.CauseStoreUnavailable, 0) {
			t.Errorf("write during exclusive erasure should return immediately: %v", err)
		}
		return nil
	}))

	_, err := sink.Put(ctx, g, req, batchunit.Transcript{Text: "late result"})
	if !errors.Is(err, queue.ErrErased) {
		t.Fatalf("late result: got %v, want ErrErased", err)
	}
	if err := sink.SetCursor(ctx, a, owner, fixedTime()); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("late cursor: got %v, want ErrErased", err)
	}
	assertRows(t, pool, owner, 0, 0)
	assertRows(t, pool, "other", 1, 2)
}

func TestEraseOwnerOnlyRemovesThatOwnersRows(t *testing.T) {
	t.Parallel()
	pool, store, sink := fixture(t)
	seed(t, store, sink, owner)
	seed(t, store, sink, "other")
	ctx := t.Context()
	must(t, store.Tenant(ctx, owner, func(sc *queue.Scope) error {
		if err := sink.EraseOwner(ctx, sc.Admitting(), "other"); !errors.Is(err, queue.ErrState) {
			t.Errorf("cross-tenant erase: got %v, want ErrState", err)
		}
		return sink.EraseOwner(ctx, sc.Admitting(), owner)
	}))
	assertRows(t, pool, owner, 0, 0)
	assertRows(t, pool, "other", 1, 2)
}

func TestPurgeExpiresAllFiveTablesAndKeepsRowsAtTheCutoff(t *testing.T) {
	t.Parallel()
	pool, store, sink := fixture(t)
	old := shadowsink.New(pool, clock.Fixed{T: fixedTime().Add(-time.Hour)})
	seed(t, store, old, owner)
	seed(t, store, sink, "other")
	n, err := sink.Purge(t.Context(), fixedTime())
	must(t, err)
	if n != 6 {
		t.Fatalf("purged %d rows, want 6", n)
	}
	assertRows(t, pool, owner, 0, 0)
	assertRows(t, pool, "other", 1, 2)
}

func TestMigrationsCoexistAreRepeatableAndRejectChecksumDrift(t *testing.T) {
	t.Parallel()
	pool, store, zero := fixture(t)
	ctx := t.Context()
	must(t, store.Migrate(ctx))
	must(t, store.Ready(ctx))
	must(t, zero.Migrate(ctx))
	must(t, zero.Ready(ctx))
	_, err := pool.Exec(ctx, "UPDATE shadow_schema SET checksum='different'")
	must(t, err)
	if err := zero.Ready(ctx); !errors.Is(err, shadowsink.ErrSchema) {
		t.Fatalf("ready: %v", err)
	}
	if err := zero.Migrate(ctx); !errors.Is(err, shadowsink.ErrSchema) {
		t.Fatalf("migrate: %v", err)
	}
	must(t, store.Ready(ctx))
}

func TestCursorStartsAtZeroAndNeverMovesBackward(t *testing.T) {
	t.Parallel()
	_, store, sink := fixture(t)
	ctx := t.Context()
	must(t, store.Tenant(ctx, owner, func(sc *queue.Scope) error {
		a := sc.Admitting()
		at, err := sink.Cursor(ctx, a, owner)
		must(t, err)
		if !at.IsZero() {
			t.Fatalf("first cursor=%v", at)
		}
		must(t, sink.SetCursor(ctx, a, owner, fixedTime()))
		must(t, sink.SetCursor(ctx, a, owner, fixedTime().Add(-time.Hour)))
		at, err = sink.Cursor(ctx, a, owner)
		must(t, err)
		if !at.Equal(fixedTime()) {
			t.Fatalf("cursor moved backward to %v", at)
		}
		return nil
	}))
}

func TestReportUsesLatestPythonObservationAndQueueSettlement(t *testing.T) {
	t.Parallel()
	pool, store, sink := fixture(t)
	seed(t, store, sink, owner)
	ctx := t.Context()
	key := shadow.Key(owner, "unit")
	job, err := batchunit.NewJob(key, owner, batchunit.Unit{
		ID: "unit", Source: batchunit.Source{Ref: "py:unit"}, OrderAt: fixedTime(),
		AudioDuration: 1235 * time.Millisecond, Route: batchunit.Provider,
	})
	must(t, err)
	must(t, store.Tenant(ctx, owner, func(sc *queue.Scope) error {
		_, _, enqueueErr := sc.Enqueue(ctx, job)
		return enqueueErr
	}))
	before, err := sink.Report(ctx)
	must(t, err)
	if before.Verdicts["P1"]["go_missing"] != 1 || before.Verdicts["P3"]["pending"] != 1 {
		t.Fatalf("a digest receipt alone must not count as terminal: %+v", before)
	}
	_, err = pool.Exec(ctx, "UPDATE queue_jobs SET state='completed', outcome='success', ready_at=NULL WHERE job_key=$1", key)
	must(t, err)
	must(t, store.Tenant(ctx, owner, func(sc *queue.Scope) error {
		older := shadow.PythonJob{SegmentID: "unit", State: "dead", Exists: true, UpdateTime: fixedTime().Add(-time.Hour)}
		return sink.RecordPython(ctx, sc.Admitting(), owner, []shadow.PythonJob{older}, nil)
	}))
	_, err = pool.Exec(ctx, "UPDATE shadow_ledger SET usage_seconds=1.234 WHERE owner=$1", owner)
	must(t, err)
	after, err := sink.Report(ctx)
	must(t, err)
	for _, check := range []string{"P1", "P2", "P3", "P4"} {
		if after.Verdicts[check]["match"] != 1 || len(after.Verdicts[check]) != 1 {
			t.Errorf("%s verdicts: %v", check, after.Verdicts[check])
		}
	}
	_, err = pool.Exec(ctx, "UPDATE shadow_ledger SET usage_seconds=1.2339 WHERE owner=$1", owner)
	must(t, err)
	outside, err := sink.Report(ctx)
	must(t, err)
	if outside.Verdicts["P3"]["speech_diff"] != 1 {
		t.Fatalf("speech difference beyond 1 ms: %v", outside.Verdicts["P3"])
	}
}

func TestObserverCountsNewAndReusedEvents(t *testing.T) {
	t.Parallel()
	sink := shadowsink.New(nil, nil)
	sink.Admitted(false)
	sink.Admitted(true)
	sink.Admitted(true)
	sink.Transcribed(false)
	sink.Transcribed(false)
	sink.Transcribed(true)
	want := shadowsink.Counters{Admitted: 1, Replayed: 2, Transcribed: 2, Reused: 1}
	if got := sink.Counts(); got != want {
		t.Fatalf("counts: got %+v, want %+v", got, want)
	}
}

func seed(t *testing.T, store *queue.Store, sink *shadowsink.Sink, owner string) {
	t.Helper()
	ctx := t.Context()
	must(t, store.Tenant(ctx, owner, func(sc *queue.Scope) error {
		a := sc.Admitting()
		usage := 1.0
		row := shadow.LedgerRow{ContentKey: "upload", SegmentIDs: []string{"unit"}, UsageCommittedSeconds: &usage}
		must(t, sink.RecordAdmission(ctx, a, owner, row, "unit", shadow.Admitted))
		must(t, sink.SetCursor(ctx, a, owner, fixedTime()))
		job := shadow.PythonJob{SegmentID: "unit", OwnerID: owner, State: "committed", Exists: true, Route: "provider", VendorAttempts: 1, UpdateTime: fixedTime()}
		result := shadow.PythonResult{SegmentID: "unit", Exists: true, LogSequence: 1, UpdateTime: fixedTime()}
		return sink.RecordPython(ctx, a, owner, []shadow.PythonJob{job}, []shadow.PythonResult{result})
	}))
	g := queue.GuardedForTest(t, owner, "job")
	_, err := sink.Put(ctx, g, batchunit.Request{Owner: owner, UnitID: "unit", Operation: "op"}, batchunit.Transcript{Text: "result"})
	must(t, err)
}

func assertRows(t *testing.T, pool *pgxpool.Pool, owner string, perTable, observations int) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	var units, decisions, python, cursors, ledger int
	must(t, pool.QueryRow(ctx, `
		SELECT (SELECT count(*) FROM shadow_units WHERE owner=$1),
			(SELECT count(*) FROM shadow_go_decisions WHERE owner=$1),
			(SELECT count(*) FROM python_observations WHERE owner=$1),
			(SELECT count(*) FROM shadow_cursors WHERE owner=$1),
			(SELECT count(*) FROM shadow_ledger WHERE owner=$1)`, owner).
		Scan(&units, &decisions, &python, &cursors, &ledger))
	if units != perTable || decisions != perTable || python != observations || cursors != perTable || ledger != perTable {
		t.Fatalf("row counts: units=%d decisions=%d python=%d cursors=%d ledger=%d", units, decisions, python, cursors, ledger)
	}
}
