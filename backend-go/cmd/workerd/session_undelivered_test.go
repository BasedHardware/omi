package main

import (
	"context"
	"fmt"
	"net"
	"strconv"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/lostreply"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A pull that fails after its claim reaches no worker, so it must not hold the recording
// until the lease ends, nor use up the attempts that keep the recording alive.
func TestAFailedPullGivesItsRecordingsBack(t *testing.T) {
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, lease: time.Minute, maxAttempts: 5}
	seedVendorWork(t, &gpu, []session.Route{session.GPU, session.GPU})
	journal := docstoretest.Open(t)
	if _, err := journal.Raw.Doc("pendant_journal_prod/"+session.OwnerKey("owner")).Set(t.Context(), map[string]any{"state": "open", "generation": 1}); err != nil {
		t.Fatal(err)
	}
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
	pull := func(limit time.Duration) (int, error) {
		ctx, cancel := context.WithTimeout(t.Context(), limit)
		defer cancel()
		leases, err := gpu.Pull(ctx, batch.PullRequest{Limit: 2, BackfillSlots: 2, MaxItemSeconds: 10})
		return len(leases), err
	}
	healthy := &sessionstore.PlanReader{Docs: journal.Store, Clock: clock.System{}}
	exec(`UPDATE session_chunks SET metadata=metadata||'{"journal_generation":1}'`)

	t.Setenv(docstoretest.HostEnv, "")
	dead, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-dead", Emulator: "127.0.0.1:1"})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := dead.Close(); err != nil {
			t.Error(err)
		}
	})
	for range 6 { // One more than the attempt cap.
		store.Plans = &sessionstore.PlanReader{Docs: dead, Clock: clock.System{}}
		if n, err := pull(300 * time.Millisecond); err == nil {
			t.Fatalf("an unreadable journal delivered %d recordings", n)
		}
		if got := rows(); got != "pending 0, pending 0" {
			t.Fatalf("after a failed pull: %s", got)
		}
		exec(`UPDATE session_chunks SET ready_at=statement_timestamp()`)
	}
	store.Plans = healthy

	// Broken stored fields never heal. That recording alone pays for the pull it stopped.
	exec(`UPDATE session_chunks SET metadata=metadata||'{"engine_epoch":"broken"}' WHERE capture_start_s=101`)
	if _, err := pull(10 * time.Second); err == nil {
		t.Fatal("unreadable metadata was delivered")
	}
	if got := rows(); got != "pending 0, pending 1" {
		t.Fatalf("after unreadable metadata: %s", got)
	}
	exec(`UPDATE session_chunks SET ready_at=statement_timestamp(),metadata=metadata-'engine_epoch'`)
	if n, err := pull(10 * time.Second); err != nil || n != 2 {
		t.Fatalf("a healthy pull delivered %d: %v", n, err)
	}
	if got, want := rows(), fmt.Sprintf("%s 1, %s 2", session.Reserved, session.Reserved); got != want {
		t.Fatalf("after delivery: %s, want %s", got, want)
	}
}

func TestARecordingIsGivenBackOnceWhenTheReplyIsLost(t *testing.T) {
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
}

func TestAnUnreadableJournalOnlyReturnsItsOwnRecording(t *testing.T) {
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, lease: time.Minute, maxAttempts: 5}
	seedVendorWork(t, &gpu, []session.Route{session.GPU, session.GPU, session.GPU})
	// Only the middle recording needs the unavailable journal reader.
	store.Plans = nil
	if _, err := pool.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"journal_generation":1}' WHERE capture_start_s=101`); err != nil {
		t.Fatal(err)
	}
	leases, err := gpu.Pull(t.Context(), batch.PullRequest{Limit: 3, BackfillSlots: 3, MaxItemSeconds: 10})
	if err != nil || len(leases) != 2 {
		t.Fatalf("delivered %d recordings, want 2: %v", len(leases), err)
	}
	for _, lease := range leases {
		if lease.Item.CaptureAt == 101 {
			t.Fatal("delivered the recording with an unreadable journal")
		}
	}
	var rows string
	if err := pool.QueryRow(t.Context(), `SELECT string_agg(state||' '||attempts,', ' ORDER BY capture_start_s) FROM session_chunks`).Scan(&rows); err != nil {
		t.Fatal(err)
	}
	if rows != "reserved 1, pending 0, reserved 1" {
		t.Fatalf("after a partial pull: %s", rows)
	}
}
