package main

import (
	"errors"
	"fmt"
	"net"
	"strconv"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/lostreply"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A pull that fails after its claim reaches no worker, so it must not hold the recording
// until the lease ends, nor use up the attempts that keep the recording alive.
func TestAFailedPullGivesItsRecordingsBack(t *testing.T) {
	t.Parallel()
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, lease: time.Minute, maxAttempts: 5}
	seedVendorWork(t, &gpu, []session.Route{session.GPU, session.GPU})
	exec := func(statement string) {
		t.Helper()
		if _, err := pool.Exec(t.Context(), statement); err != nil {
			t.Fatal(err)
		}
	}
	rows := func() (summary string) {
		t.Helper()
		if err := pool.QueryRow(t.Context(), `SELECT string_agg(state||' '||attempts,', ' ORDER BY capture_start_s) FROM session_chunks`).Scan(&summary); err != nil {
			t.Fatal(err)
		}
		return summary
	}
	pull := func() (int, error) {
		leases, err := gpu.Pull(t.Context(), batch.PullRequest{Limit: 2, BackfillSlots: 2, MaxItemSeconds: 10})
		return len(leases), err
	}
	// Broken stored fields never heal. That recording alone pays for the pull it stopped.
	exec(`UPDATE session_chunks SET metadata=metadata||'{"engine_epoch":"broken"}' WHERE capture_start_s=101`)
	if _, err := pull(); err == nil {
		t.Fatal("unreadable metadata was delivered")
	}
	if got := rows(); got != "pending 0, pending 1" {
		t.Fatalf("after unreadable metadata: %s", got)
	}
	exec(`UPDATE session_chunks SET ready_at=statement_timestamp(),metadata=metadata-'engine_epoch'`)
	if n, err := pull(); err != nil || n != 2 {
		t.Fatalf("a healthy pull delivered %d: %v", n, err)
	}
	if got, want := rows(), fmt.Sprintf("%s 1, %s 2", session.Reserved, session.Reserved); got != want {
		t.Fatalf("after delivery: %s, want %s", got, want)
	}
}

func TestARecordingIsGivenBackOnceWhenTheReplyIsLost(t *testing.T) {
	t.Parallel()
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, lease: time.Minute, maxAttempts: 5}
	seedVendorWork(t, &gpu, []session.Route{session.GPU})
	if _, err := pool.Exec(t.Context(), `UPDATE session_chunks SET attempts=2`); err != nil {
		t.Fatal(err)
	}
	packed, err := store.ClaimGPU(t.Context(), 1, 1, 10, time.Minute, 5)
	if err != nil || len(packed) != 1 {
		t.Fatalf("claimed %d, %v", len(packed), err)
	}
	config := pool.Config()
	proxied, lost := lostreply.Proxy(t, net.JoinHostPort(config.ConnConfig.Host, strconv.Itoa(int(config.ConnConfig.Port))), "attempts=c.attempts-")
	host, port, err := net.SplitHostPort(proxied)
	if err != nil {
		t.Fatal(err)
	}
	number, err := strconv.ParseUint(port, 10, 16)
	if err != nil {
		t.Fatal(err)
	}
	config.ConnConfig.Host, config.ConnConfig.Port = host, uint16(number)
	// One round trip per statement, so the request that carries the SQL also runs it.
	config.ConnConfig.DefaultQueryExecMode = pgx.QueryExecModeExec
	lossy, err := pgxpool.NewWithConfig(t.Context(), config)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(lossy.Close)
	gpu.store = sessionstore.New(lossy, q)
	if err := gpu.undeliver(t.Context(), packed, ""); err == nil || lost() != 1 {
		t.Fatalf("the lost reply reported %v after %d lost replies", err, lost())
	}
	if err := gpu.undeliver(t.Context(), packed, ""); err != nil {
		t.Fatal(err)
	}
	var state string
	var attempts int
	if err := pool.QueryRow(t.Context(), `SELECT state,attempts FROM session_chunks`).Scan(&state, &attempts); err != nil {
		t.Fatal(err)
	}
	if state != string(session.Pending) || attempts != 2 {
		t.Fatalf("%s with %d attempts, want pending with 2", state, attempts)
	}
	// Retrying the old cleanup after a fresh claim must not release that worker's lease.
	gpu.store = store
	if _, err := pool.Exec(t.Context(), `UPDATE session_chunks SET ready_at=statement_timestamp()`); err != nil {
		t.Fatal(err)
	}
	req := batch.PullRequest{Limit: 1, BackfillSlots: 1, MaxItemSeconds: 10}
	if leases, err := gpu.Pull(t.Context(), req); err != nil || len(leases) != 1 {
		t.Fatalf("redelivery returned %d leases: %v", len(leases), err)
	}
	if err := gpu.undeliver(t.Context(), packed, ""); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(t.Context(), `UPDATE session_chunks SET ready_at=statement_timestamp()`); err != nil {
		t.Fatal(err)
	}
	if leases, err := gpu.Pull(t.Context(), req); err != nil || len(leases) != 0 {
		t.Fatalf("duplicate delivery returned %d leases: %v", len(leases), err)
	}
}

func TestRetiredJournalExhaustsOnlyItsOwnAttempts(t *testing.T) {
	t.Parallel()
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, lease: time.Minute, maxAttempts: 2}
	seedVendorWork(t, &gpu, []session.Route{session.GPU, session.GPU, session.GPU})
	if _, err := pool.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"journal_generation":1}' WHERE capture_start_s=101`); err != nil {
		t.Fatal(err)
	}
	req := batch.PullRequest{Limit: 3, BackfillSlots: 3, MaxItemSeconds: 10}
	for attempt := 1; attempt <= gpu.maxAttempts; attempt++ {
		if leases, err := gpu.Pull(t.Context(), req); !errors.Is(err, session.ErrInvalid) || len(leases) != 0 {
			t.Fatalf("attempt %d delivered %d leases: %v", attempt, len(leases), err)
		}
		if _, err := pool.Exec(t.Context(), `UPDATE session_chunks SET ready_at=statement_timestamp()`); err != nil {
			t.Fatal(err)
		}
	}
	leases, err := gpu.Pull(t.Context(), req)
	if err != nil || len(leases) != 2 || leases[0].Item.CaptureAt != 100 || leases[1].Item.CaptureAt != 102 {
		t.Fatalf("expected both valid recordings after the attempt cap, got %d leases: %v", len(leases), err)
	}
	var rows string
	if err := pool.QueryRow(t.Context(), `SELECT string_agg(state||' '||attempts,', ' ORDER BY capture_start_s) FROM session_chunks`).Scan(&rows); err != nil {
		t.Fatal(err)
	}
	if rows != "reserved 1, failed 2, reserved 1" {
		t.Fatalf("after retry: %s", rows)
	}
}
