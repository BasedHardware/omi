package batchunit_test

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestProviderFundingParksAndReopensDispatch(t *testing.T) {
	t.Parallel()
	for _, scenario := range []struct {
		name                         string
		denyAfterPrepare, forceDrain bool
	}{
		{"first_check_grant", false, false},
		{"second_check_grant", true, false},
		{"first_check_forced_drain", false, true},
		{"second_check_forced_drain", true, true},
	} {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()
			ctx := t.Context()
			policy := queuetest.Policy()
			policy.DispatchEntitlementHold = true
			r := newRigWithPolicy(t, policy)
			gpu := unit("gpu", "audio/gpu")
			gpu.Route, gpu.RunAt = batchunit.Parakeet, time.Now().Add(time.Hour)
			gpu.OrderAt = gpu.OrderAt.Add(time.Minute)
			gpuJob := r.admit(t, gpu)
			conn, connectErr := pgx.Connect(ctx, r.URL)
			if connectErr != nil {
				t.Fatal(connectErr)
			}
			t.Cleanup(func() {
				if err := conn.Close(context.WithoutCancel(ctx)); err != nil {
					t.Error(err)
				}
			})
			readGPU := func() string {
				t.Helper()
				var row string
				if err := conn.QueryRow(ctx, `SELECT to_jsonb(j)::text FROM queue_jobs j WHERE job_key=$1`, gpuJob.Key).Scan(&row); err != nil {
					t.Fatal(err)
				}
				return row
			}
			beforeGPU := readGPU()

			denied := queue.EntitlementSnapshot{Generation: 2, Exhausted: true}
			r.accounts.fact = denied
			if scenario.denyAfterPrepare {
				r.accounts.fact = queue.EntitlementSnapshot{Generation: 1}
				r.accounts.runnableFacts = []queue.EntitlementSnapshot{r.accounts.fact, denied}
			}
			provider := unit("ja", "audio/ja")
			provider.Route = batchunit.Provider
			provider.AudioDuration, provider.CustodyDeadline = time.Minute, time.Now().Add(time.Hour)
			job := r.admit(t, provider)
			if job.State != queue.StateReady {
				t.Fatalf("provider intake: %s", job.State)
			}
			workers := r.start()
			held := r.Until(job.Key, "park or settle", func(j queue.Job) bool {
				return j.State == queue.StateWaiting || j.Outcome != nil
			})
			workers.Stop()
			if held.State != queue.StateWaiting || held.Attempts != 0 || held.Ordered ||
				held.Reason == nil || *held.Reason != queue.CauseAllowanceExhausted {
				t.Fatalf("provider hold: %+v", held)
			}
			var parked bool
			if err := conn.QueryRow(ctx, `SELECT dispatch_hold AND ready_at IS NULL FROM queue_jobs WHERE job_key=$1`, job.Key).Scan(&parked); err != nil || !parked {
				t.Fatalf("park did not close the dispatch schedule: %v %v", parked, err)
			}
			if charges, calls := r.vendor.ledger(); charges != 0 || len(calls) != 0 ||
				(r.vendor.prepared == 1) != scenario.denyAfterPrepare {
				t.Fatalf("held: prepares=%d calls=%d charges=%d", r.vendor.prepared, len(calls), charges)
			}

			store := r.Store
			r.accounts.fact = queue.EntitlementSnapshot{Generation: 3}
			release := func() error { return store.Release(ctx, "owner", queue.Entitlement, 3) }
			if scenario.forceDrain {
				policy.DispatchEntitlementHold = false
				var openErr error
				store, openErr = queue.Open(ctx, r.URL, policy, []queue.Kind{batchunit.Declaration()}, nil, clock.System{})
				if openErr != nil {
					t.Fatal(openErr)
				}
				defer store.Close()
				release = func() error { return store.CheckEntitlements(ctx, r.service.Entitlement) }
			}
			if err := release(); err != nil {
				t.Fatal(err)
			}
			reopened, readErr := store.Get(ctx, job.Key)
			if readErr != nil || reopened.State != queue.StateReady || reopened.Token == held.Token || !reopened.Ordered {
				t.Fatalf("reopened dispatch: %+v %v", reopened, readErr)
			}
			for range 3 {
				if err := release(); err != nil {
					t.Fatal(err)
				}
			}
			if again, err := store.Get(ctx, job.Key); err != nil || again.Token != reopened.Token {
				t.Fatalf("duplicate release rotated token: %+v %v", again, err)
			}
			afterRelease, err := queue.Start(ctx, store, map[string]queue.Handler{batchunit.Kind: r.service}, func(err error) {
				t.Error(err)
			})
			if err != nil {
				t.Fatal(err)
			}
			done := r.Settled(job.Key)
			afterRelease.Stop()
			if *done.Outcome != queue.TerminalSuccess || done.Attempts != 1 {
				t.Fatalf("provider completion: %+v", done)
			}
			if charges, calls := r.vendor.ledger(); charges != 1 || len(calls) != 1 {
				t.Fatalf("released provider: calls=%d charges=%d", len(calls), charges)
			}
			if afterGPU := readGPU(); afterGPU != beforeGPU {
				t.Fatal("provider park or release mutated the GPU job")
			}
		})
	}
}

func TestDispatchFundedAdmitRequiresHoldMetadataAndKeepsDuplicateReplay(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	policy := queuetest.Policy()
	policy.DispatchEntitlementHold = true
	r := newRigWithPolicy(t, policy)
	r.accounts.fact = queue.EntitlementSnapshot{Generation: 2, Exhausted: true}

	for _, tc := range []struct {
		name     string
		deadline time.Time
		duration time.Duration
	}{
		{"missing_deadline", time.Time{}, 2 * time.Second},
		{"missing_duration", time.Now().Add(time.Hour), 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			u := unit("prov-"+tc.name, "audio/"+tc.name)
			u.Route = batchunit.Provider
			u.CustodyDeadline = tc.deadline
			u.AudioDuration = tc.duration
			if _, err := r.service.Admit(ctx, "owner", u); !errors.Is(err, queue.ErrHoldMetadata) {
				t.Fatalf("expected ErrHoldMetadata, got %v", err)
			}
		})
	}

	valid := unit("prov-valid", "audio/valid")
	valid.Route = batchunit.Provider
	valid.CustodyDeadline = time.Now().Add(time.Hour)
	valid.AudioDuration = 2 * time.Second
	first, err := r.service.Admit(ctx, "owner", valid)
	if err != nil {
		t.Fatalf("valid dispatch-funded admit: %v", err)
	}
	replay := valid
	replay.CustodyDeadline = time.Time{}
	replay.AudioDuration = 0
	again, err := r.service.Admit(ctx, "owner", replay)
	if err != nil || again.Key != first.Key {
		t.Fatalf("duplicate replay without metadata: job=%+v err=%v", again, err)
	}
}
