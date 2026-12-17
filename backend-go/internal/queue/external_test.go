package queue

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

const finalizationKind = "finalization"

func leaseExternal(t *testing.T, ctx context.Context, s *Store) Leased {
	t.Helper()
	jobs, err := s.LeaseExternal(ctx, []string{kindDemo}, 1)
	if err != nil || len(jobs) != 1 {
		t.Fatalf("leases = %d, err = %v", len(jobs), err)
	}
	return jobs[0]
}

func TestExternalClaimChargesAndReclaims(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("compute", "tenant"))
	first := leaseExternal(t, ctx, s)
	persisted, err := s.Get(ctx, first.Key)
	if err != nil || persisted.Attempts != 1 || first.Attempts != 1 || first.Token <= 0 {
		t.Fatalf("first lease = %+v, persisted attempts = %d, err = %v", first, persisted.Attempts, err)
	}
	jobs, err := s.LeaseExternal(ctx, []string{kindDemo}, 1)
	if err != nil || len(jobs) != 0 {
		t.Fatalf("already leased: count = %d, err = %v", len(jobs), err)
	}
	if renewErr := s.RenewExternal(ctx, first.Key, first.Token); renewErr != nil {
		t.Fatal(renewErr)
	}
	due(t, ctx, s, first.Key)
	if renewErr := s.RenewExternal(ctx, first.Key, first.Token); renewErr != nil {
		t.Fatalf("renew lapsed claim before takeover: %v", renewErr)
	}
	due(t, ctx, s, first.Key)
	second := leaseExternal(t, ctx, s)
	if second.Key != first.Key || second.Token <= first.Token || second.Attempts != 2 {
		t.Fatalf("reclaimed lease = %+v", second)
	}
	assertStaleExternal(t, ctx, s, first)
	due(t, ctx, s, second.Key)
	if settleErr := s.SettleExternal(ctx, second.Key, second.Token, DoneAt("late", []byte(`{"receipt":true}`))); settleErr != nil {
		t.Fatal(settleErr)
	}
	persisted, err = s.Get(ctx, second.Key)
	if err != nil || persisted.State != StateCompleted || persisted.Step != "late" {
		t.Fatalf("settled job = %+v, err = %v", persisted, err)
	}
	assertStaleExternal(t, ctx, s, second)
}

func assertStaleExternal(t *testing.T, ctx context.Context, s *Store, stale Leased) {
	t.Helper()
	if err := s.RenewExternal(ctx, stale.Key, stale.Token); !errors.Is(err, ErrLease) {
		t.Fatalf("stale renewal: %v", err)
	}
	for _, outcome := range []Outcome{Done(), Hold(CauseNone, time.Hour), Abort()} {
		if err := s.SettleExternal(ctx, stale.Key, stale.Token, outcome); !errors.Is(err, ErrLease) {
			t.Fatalf("stale settlement: %v", err)
		}
	}
}

func TestExternalClaimsExcludeFinalization(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	kinds := append(testKinds(), Kind{Name: finalizationKind, Formats: []int{2}, Steps: []string{"load"}})
	s := openStore(t, pgtest.New(t), testConfig(), kinds)
	finalization := demo("finalize", "tenant")
	finalization.Kind, finalization.Format, finalization.Step = finalizationKind, 2, "load"
	enqueue(t, ctx, s, finalization)
	enqueue(t, ctx, s, demo("compute", "tenant"))
	if job := leaseExternal(t, ctx, s); job.Key != "compute" {
		t.Fatalf("claimed %q", job.Key)
	}
	job, err := s.Get(ctx, finalization.Key)
	if err != nil || job.State != StateReady || job.Attempts != 0 {
		t.Fatalf("unrequested kind = %+v, err = %v", job, err)
	}
}

func TestExternalEraseRefusesSettlement(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("compute", "tenant"))
	leased := leaseExternal(t, ctx, s)
	if err := s.EraseQueue(ctx, leased.Tenant); err != nil {
		t.Fatal(err)
	}
	assertStaleExternal(t, ctx, s, leased)
}

func TestExternalExhaustionParks(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	cfg := testConfig()
	cfg.MaxAttempts = 1
	s := openStore(t, pgtest.New(t), cfg, testKinds())
	enqueue(t, ctx, s, demo("compute", "tenant"))
	first := leaseExternal(t, ctx, s)
	due(t, ctx, s, first.Key)
	takeover := leaseExternal(t, ctx, s)
	if takeover.ReconcileCause == nil || *takeover.ReconcileCause != CauseLeaseExpired {
		t.Fatalf("takeover has no expiry intent: %+v", takeover)
	}
	if err := s.SettleExternal(ctx, takeover.Key, takeover.Token, Retry(CauseLeaseExpired, 0)); err != nil {
		t.Fatal(err)
	}
	job, err := s.Get(ctx, takeover.Key)
	if err != nil || job.State != StateParked || job.Outcome == nil || *job.Outcome != TerminalFailure {
		t.Fatalf("exhausted job = %+v, err = %v", job, err)
	}
}
