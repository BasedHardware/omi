package batchstore

import (
	"context"
	"errors"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestGrantBindsTheCurrentExternalClaim(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "compute", Epoch: 1}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	u, d := staged(owner, "upload", 2, unit("segment", 10, rules.Pending))
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	job := stageJob(t, h, d.Units[0], batch.KindComputeFresh)
	must(t, s.Activate(ctx, a, receipt(u, d), []queue.NewJob{job}))
	claims, err := h.Store.LeaseExternal(ctx, []string{job.Kind}, 1)
	must(t, err)
	if len(claims) != 1 {
		t.Fatalf("expected a compute lease: %+v", claims)
	}
	lease := batch.ExternalLease{Key: d.Units[0].Unit.Key, JobKey: job.Key, Token: claims[0].Token,
		Attempt: claims[0].Attempts}
	got, err := s.LeasedUnit(ctx, a, lease)
	must(t, err)
	if got.Key != lease.Key || got.PrivacyGeneration != 2 {
		t.Fatalf("wrong leased input: %+v", got)
	}
	grant := batch.ComputeGrant{Allowed: true, UsagePeriod: "fixture"}
	must(t, s.Grant(ctx, a, lease, grant))
	must(t, s.Grant(ctx, a, lease, grant))
	grant.Allowed = false
	if err := s.Grant(ctx, a, lease, grant); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("changed grant replaced the first grant: %v", err)
	}
	must(t, h.Store.SettleExternal(ctx, job.Key, lease.Token, queue.Done()))
	if err := s.Grant(ctx, a, lease, grant); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("settled token still grants compute: %v", err)
	}
}

type refusingExternalSettler struct{}

func (refusingExternalSettler) SettleExternalTx(context.Context, pgx.Tx, string, string, int64, queue.Outcome) error {
	return queue.ErrDeferred
}

func TestExternalSettlementRollsBackWhenQueueRefuses(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "external", Epoch: 1}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	u, d := staged(owner, "upload", 2, unit("segment", 10, rules.Pending))
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	job := stageJob(t, h, d.Units[0], batch.KindComputeFresh)
	must(t, s.Activate(ctx, a, receipt(u, d), []queue.NewJob{job}))
	claims, err := h.Store.LeaseExternal(ctx, []string{job.Kind}, 1)
	must(t, err)
	if len(claims) != 1 {
		t.Fatal("missing compute lease")
	}
	e := External{Store: s, Settler: refusingExternalSettler{}, MaxAttempts: 3}
	lease := batch.ExternalLease{Key: d.Units[0].Unit.Key, JobKey: job.Key, Token: claims[0].Token, Attempt: claims[0].Attempts}
	observed, err := e.ObserveComputeClaim(ctx, a, lease, false)
	must(t, err)
	if observed.Attempt != 1 {
		t.Fatalf("first claim: %+v", observed)
	}
	request, auth, err := e.ComputePolicyFacts(ctx, a, lease)
	must(t, err)
	if request.TotalAudioSeconds != 1 || auth.ContentID != u.ContentID {
		t.Fatalf("wrong policy facts: %+v", request)
	}
	_, err = e.SettleExternal(ctx, a, batch.Settlement{Lease: lease, Action: rules.ComputeComplete},
		rules.ComputeDecision{Disposition: rules.ComputeReady, Result: &batch.ResultReceipt{
			Object: batch.ObjectRef{URI: "gs://fixture/result", Generation: 2}, Outcome: rules.Success,
		}}, queue.Done())
	if !errors.Is(err, queue.ErrDeferred) {
		t.Fatalf("queue refusal: %v", err)
	}
	snapshot, err := e.InspectExternal(ctx, a, lease)
	must(t, err)
	if snapshot.CurrentToken != lease.Token || snapshot.SettledResult != nil {
		t.Fatalf("partial settlement: %+v", snapshot)
	}
}
