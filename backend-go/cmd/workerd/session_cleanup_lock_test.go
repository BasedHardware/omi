package main

import (
	"context"
	"errors"
	"net/http"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A settle that waits for its session while the session is fenced finds it deleted, but Postgres leaves it the lock.
// The trigger stops the settle between that lock and its chunk, where the cleanup used to take the chunk first.
func TestACleanupWaitsForASettleThatStillHoldsItsDeletedSession(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatal(code)
	}
	leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim %d, %v", len(leases), err)
	}
	held := leases[0]
	f.scope(func(a queue.Admitting) error {
		ok, authErr := f.store.Authorize(ctx, a, held.Chunk.Key, held.Reservation())
		if authErr == nil && !ok {
			authErr = session.ErrLease
		}
		return authErr
	})
	if _, err = f.pool.Exec(ctx, `CREATE FUNCTION pause() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN PERFORM pg_advisory_xact_lock(7); RETURN NULL; END';
		CREATE TRIGGER pause BEFORE UPDATE ON session_chunks FOR EACH STATEMENT EXECUTE FUNCTION pause()`); err != nil {
		t.Fatal(err)
	}
	waiting := func(n int) {
		t.Helper()
		for f.count("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'") != n {
			if ctx.Err() != nil {
				t.Fatalf("%d writers do not wait", n)
			}
			time.Sleep(5 * time.Millisecond)
		}
	}
	// The blockers get their own connections: the writers and the count need the pool, which has only four on a small machine.
	blockers, err := pgxpool.New(ctx, f.pool.Config().ConnString())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(blockers.Close)
	hold := func(query string) (release func()) {
		t.Helper()
		tx, beginErr := blockers.Begin(ctx)
		if beginErr != nil {
			t.Fatal(beginErr)
		}
		release = sync.OnceFunc(func() {
			if undo := tx.Rollback(context.WithoutCancel(ctx)); undo != nil && !errors.Is(undo, pgx.ErrTxClosed) {
				t.Error(undo)
			}
		})
		t.Cleanup(release) // Close waits for the transaction when the test stops early.
		if _, beginErr = tx.Exec(ctx, query); beginErr != nil {
			t.Fatal(beginErr)
		}
		return release
	}
	run := func(do func() error) chan error {
		done := make(chan error, 1)
		go func() { done <- do() }()
		return done
	}
	if err = f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
		t.Fatal(err)
	}
	resume, publish := hold("SELECT pg_advisory_xact_lock(7)"), hold("SELECT FROM sessions FOR NO KEY UPDATE")
	fenced := run(f.purgePass)
	waiting(1)
	settled := run(func() error {
		return f.queue.Tenant(ctx, f.uid, func(sc *queue.Scope) error {
			_, settleErr := f.store.Settle(ctx, sc.Admitting(), held.Chunk.Key, held.Reservation(), session.Result{Paid: true})
			return settleErr
		})
	})
	waiting(2)
	publish()
	if err = <-fenced; err != nil {
		t.Fatal(err)
	}
	waiting(1)
	cleaned := run(f.purgePass)
	waiting(2)
	resume()
	if err = <-settled; err != nil && !errors.Is(err, session.ErrLease) {
		t.Errorf("settle: %v", err)
	}
	if err = <-cleaned; err != nil {
		t.Errorf("cleanup: %v", err)
	}
	if err = f.purgePass(); err != nil {
		t.Fatal(err)
	}
	if left := f.count("SELECT (SELECT count(*) FROM sessions)+(SELECT count(*) FROM session_chunks)"); left != 0 {
		t.Fatalf("%d rows outlived the deletion", left)
	}
}
