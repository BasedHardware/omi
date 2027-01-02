package queue

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

// Wait for the competing backend to actually reach the lock we hold.
func waitForBlockedClient(t *testing.T, ctx context.Context, s *Store, tx pgx.Tx) {
	t.Helper()
	eventually(t, ctx, "another connection waits for this transaction", func() bool {
		var waiting bool
		err := s.pool.QueryRow(ctx, `SELECT EXISTS (
 SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND $1=ANY(pg_blocking_pids(pid))
)`, int64(tx.Conn().PgConn().PID())).Scan(&waiting)
		if err != nil {
			t.Fatal(err)
		}
		return waiting
	})
}

func TestHoldPausesTenantBeforeReleasingJob(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("first", "tenant"))
	r := claim(t, ctx, s)
	enqueue(t, ctx, s, demo("second", "tenant"))
	held := make(chan error, 1)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT job_key FROM queue_jobs WHERE job_key=$1 FOR UPDATE", r.job.Key); err != nil {
			return err
		}
		go func() { held <- r.hold(ctx, "accountdeleting", time.Hour) }()
		waitForBlockedClient(t, ctx, s, tx)
		// Hold is now waiting to release the first job. A peer must already
		// see the tenant pause, even though the second job is due.
		if other, err := tryClaim(ctx, s); !errors.Is(err, ErrAbsent) {
			t.Errorf("peer claimed during hold: %v, %v", other, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := <-held; err != nil {
		t.Fatal(err)
	}
}

func TestScheduledResumeHandsBackClaimWhenStopWinsLaunch(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, gated(demo("job", "tenant")))
	workerCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	// Leave the supervisor's unbuffered channel without a receiver. This
	// holds launch at the actual handoff, after commit and before any handler.
	w := &Workers{store: s, can: everything(s), slots: make(chan struct{}, 1), spawn: make(chan func(context.Context)),
		done: workerCtx.Done(), stop: cancel, report: func(err error) { t.Error(err) }}
	w.wg.Go(func() { w.resumeNow(workerCtx, "job", "live-secret") })
	defer w.Stop()
	eventually(t, ctx, "the scheduled resume has committed its claim", func() bool {
		j, err := s.Get(ctx, "job")
		if err != nil {
			t.Fatal(err)
		}
		return j.State == StateLeased && j.Attempts == 1
	})
	w.Stop()
	j, err := s.Get(ctx, "job")
	if err != nil || j.State != StateBlocked || j.Attempts != 0 || len(w.slots) != 0 {
		t.Fatalf("scheduled resume did not hand back its claim and slot: %+v, %v", j, err)
	}
}

func TestAdmissionSeesEraseCommittedWhileWaitingForLock(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	admitted := make(chan error, 1)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+tenantLock+")", "tenant"); err != nil {
			return err
		}
		go func() {
			admitted <- s.Tenant(ctx, "tenant", func(*Scope) error { t.Error("admitted erased tenant"); return nil })
		}()
		waitForBlockedClient(t, ctx, s, tx)
		_, err := tx.Exec(ctx, "INSERT INTO queue_erasure(tenant_hash) VALUES ("+tenantHashSQL+")", "tenant")
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := <-admitted; !errors.Is(err, ErrErased) {
		t.Fatalf("admission after erase: %v", err)
	}
}

type countQueries struct{ calls int }

func (q *countQueries) TraceQueryStart(ctx context.Context, _ *pgx.Conn, _ pgx.TraceQueryStartData) context.Context {
	q.calls++
	return ctx
}

func (*countQueries) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

func TestTenantScopeTakesTwoClientStatements(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	cfg := s.pool.Config()
	trace := &countQueries{}
	cfg.ConnConfig.Tracer = trace
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	local := &Store{pool: pool}
	if err := local.Tenant(ctx, "tenant", func(*Scope) error { return nil }); err != nil {
		t.Fatal(err)
	}
	if trace.calls != 2 {
		t.Fatalf("admission barrier and unlock took %d client statements, want 2", trace.calls)
	}
}

func TestLostLeaseCannotPauseTenant(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	url := pgtest.New(t)
	s := openStore(t, url, testConfig(), testKinds())
	peer := openStore(t, url, testConfig(), testKinds())
	enqueue(t, ctx, s, demo("job", "tenant"))
	old := claim(t, ctx, s)
	due(t, ctx, s, old.job.Key)
	stolen, err := tryClaim(ctx, peer)
	if err != nil || stolen.job.Key != old.job.Key || stolen.job.Token == old.lease.token {
		t.Fatalf("steal: %+v %v", stolen, err)
	}
	if holdErr := old.hold(ctx, "accountdeleting", time.Hour); !errors.Is(holdErr, ErrLease) {
		t.Fatalf("lost lease hold: %v", holdErr)
	}
	var paused bool
	if scanErr := s.pool.QueryRow(ctx, "SELECT check_after > clock_timestamp() FROM queue_tenants WHERE uid=$1", "tenant").Scan(&paused); scanErr != nil {
		t.Fatal(scanErr)
	}
	if paused {
		t.Fatal("lost lease moved check_after into the future")
	}
	enqueue(t, ctx, s, demo("sibling", "tenant"))
	next, err := tryClaim(ctx, peer)
	if err != nil || next.job.Key != "sibling" {
		t.Fatalf("sibling hidden by stale hold: %+v %v", next, err)
	}
}

// Commit on the real connection, then cancel before pgx can acknowledge it.
type lostCommitReply struct {
	cancel context.CancelFunc
	err    error
}

func (l *lostCommitReply) TraceQueryStart(ctx context.Context, conn *pgx.Conn, data pgx.TraceQueryStartData) context.Context {
	if data.SQL == "commit" {
		l.err = conn.PgConn().Exec(ctx, "commit").Close()
		l.cancel()
	}
	return ctx
}

func (*lostCommitReply) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

func loseCommitReply(t *testing.T, s *Store, claim func(context.Context, *Store) error) {
	t.Helper()
	ctx := t.Context()
	claimCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	trace := &lostCommitReply{cancel: cancel}
	cfg := s.pool.Config()
	cfg.ConnConfig.Tracer = trace
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	local := &Store{pool: pool, kinds: s.kinds, cfg: s.cfg, clock: s.clock}
	err = claim(claimCtx, local)
	if !errors.Is(err, context.Canceled) || trace.err != nil {
		t.Fatalf("claim error = %v, server commit = %v", err, trace.err)
	}
}

func TestFilteredClaimLostCommitReplyRefundsAttempt(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	n := demo("job", "tenant")
	n.AudioDuration = time.Second
	enqueue(t, ctx, s, n)
	loseCommitReply(t, s, func(ctx context.Context, local *Store) error {
		_, err := local.LeaseExternalWithOptions(ctx, []string{kindDemo}, 1, ExternalLeaseOptions{MaxAudioSeconds: 1})
		return err
	})
	assertExternalFilterJob(t, ctx, s, n.Key, StateReady, 0)
}

func TestClaimLostCommitReplyRefundsAttempt(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, gated(demo("job", "tenant")))
	loseCommitReply(t, s, func(ctx context.Context, local *Store) error {
		_, err := local.claim(ctx, claimRequest{key: "job", secret: "live-secret", can: everything(s)})
		return err
	})
	j, err := s.Get(ctx, "job")
	if err != nil || j.State != StateBlocked || j.Attempts != 0 {
		t.Fatalf("unlaunched claim was not refunded: %+v %v", j, err)
	}
}

func TestHoldAfterLeaseDeadline(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("first", "tenant"))
	r := claim(t, ctx, s)
	due(t, ctx, s, r.job.Key)
	apply(t, r, Hold("accountdeleting", time.Hour))
	assertExternalFilterJob(t, ctx, s, r.job.Key, StateWaiting, 0)
	enqueue(t, ctx, s, demo("second", "tenant"))
	if _, err := tryClaim(ctx, s); !errors.Is(err, ErrAbsent) {
		t.Fatalf("sibling during hold: %v", err)
	}
}

func TestHoldRacingTakeoverCannotPauseTenant(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("first", "tenant"))
	old := claim(t, ctx, s)
	held := make(chan error, 1)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "UPDATE queue_jobs SET ready_at=statement_timestamp(),lease_until=statement_timestamp()"); err != nil {
			return err
		}
		next, _, err := s.claimTx(ctx, tx, claimRequest{can: everything(s)})
		if err != nil || next == nil {
			t.Fatalf("takeover: %v %v", next, err)
		}
		go func() { held <- old.hold(ctx, "accountdeleting", time.Hour) }()
		waitForBlockedClient(t, ctx, s, tx)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := <-held; !errors.Is(err, ErrLease) {
		t.Fatalf("old hold: %v", err)
	}
	enqueue(t, ctx, s, demo("second", "tenant"))
	if next := claim(t, ctx, s); next.job.Key != "second" {
		t.Fatalf("claimed %s", next.job.Key)
	}
}

func TestResumeDeadlineWhileWaitingForRow(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	job := enqueue(t, ctx, s, gated(demo("blocked", "tenant")))
	if _, err := s.pool.Exec(ctx, "UPDATE queue_jobs SET ready_at=clock_timestamp()+interval '1 second'"); err != nil {
		t.Fatal(err)
	}
	result := make(chan error, 1)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT job_key FROM queue_jobs FOR UPDATE"); err != nil {
			return err
		}
		go func() {
			_, err := resume(ctx, s, job.Key)
			result <- err
		}()
		waitForBlockedClient(t, ctx, s, tx)
		_, err := tx.Exec(ctx, "SELECT pg_sleep(greatest(0,extract(epoch FROM ready_at-clock_timestamp()))) FROM queue_jobs")
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := <-result; !errors.Is(err, ErrState) {
		t.Fatalf("resume after deadline: %v", err)
	}
}

func TestTenantPoolLeavesWorkerConnectionsFreeAndHonorsErase(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	p, err := s.OpenTenantPool(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	before := s.pool.Stat().AcquiredConns()
	err = p.Tenant(ctx, time.Second, "tenant", func(sc *Scope) error {
		if s.pool.Stat().AcquiredConns() != before || p.pool.Stat().AcquiredConns() != 1 || sc.Admitting().Tenant() != "tenant" {
			t.Fatal("barrier borrowed a worker connection or lost its owner")
		}
		if busy := p.Tenant(ctx, 10*time.Millisecond, "other", func(*Scope) error { t.Fatal("overcommitted"); return nil }); !errors.Is(busy, ErrDeferred) {
			t.Fatalf("second owner: %v", busy)
		}
		return s.Tenant(ctx, "tenant", func(*Scope) error { return nil })
	})
	if err != nil {
		t.Fatal(err)
	}
	if err = s.Erase(ctx, "tenant", func() error { return nil }); err != nil {
		t.Fatal(err)
	}
	err = p.Tenant(ctx, time.Second, "tenant", func(*Scope) error { t.Fatal("admitted erased tenant"); return nil })
	if !errors.Is(err, ErrErased) {
		t.Fatalf("erasure: %v", err)
	}
}
