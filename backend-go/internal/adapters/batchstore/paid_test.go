package batchstore

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type paidProbe struct {
	store   *Store
	unit    batch.Unit
	results chan error
}

func (p paidProbe) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		request := batch.PaidRequest{Unit: p.unit, Operation: g.Operation(batch.StepSpeech), Service: "fixture"}
		first, err := p.store.Reserve(ctx, g, request)
		if err != nil {
			return err
		}
		if !first.Created || first.State != batch.PaidReserved {
			return errors.New("first reservation did not authorize a send")
		}
		replay, err := p.store.Reserve(ctx, g, request)
		if err != nil {
			return err
		}
		if replay.Created || replay.State != batch.PaidReserved {
			return errors.New("reservation replay could authorize another send")
		}
		result := batch.ResultReceipt{Operation: request.Operation, Outcome: rules.Success,
			Object: batch.ObjectRef{URI: "gs://fixture/paid-result", Generation: 4}}
		settled := batch.PaidOperation{State: batch.PaidCommitted, Receipt: &result}
		if err := p.store.Settle(ctx, g, request, settled); err != nil {
			return err
		}
		if err := p.store.Settle(ctx, g, request, settled); err != nil {
			return err
		}
		recovered, err := p.store.Reserve(ctx, g, request)
		if err != nil {
			return err
		}
		if recovered.Created || recovered.State != batch.PaidCommitted || recovered.Receipt == nil ||
			!sameReceipt(*recovered.Receipt, result) {
			return errors.New("settled operation did not recover its first receipt")
		}
		result.Object.Generation++
		if err := p.store.Settle(ctx, g, request, settled); !errors.Is(err, ErrConflict) {
			return errors.New("a conflicting paid receipt replaced the first receipt")
		}
		return nil
	})
	p.results <- err
	if err != nil {
		return queue.Fail(batch.CauseStepFailed)
	}
	return queue.Done()
}

func (paidProbe) Exhausted(context.Context, *queue.Reconcile) queue.Resolution { return queue.Park() }

func TestPaidReservationAndReceiptReplay(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "paid", Epoch: 1}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	item := unit("speech", 1, rules.Pending)
	item.Unit.Route = rules.Provider
	u, d := staged(owner, "upload", 4, item)
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	job := stageJob(t, h, d.Units[0], batch.KindProvider)
	must(t, s.Activate(ctx, a, receipt(u, d), []queue.NewJob{job}))
	results := make(chan error, 1)
	h.Start(map[string]queue.Handler{job.Kind: paidProbe{store: s, unit: d.Units[0].Unit, results: results}})
	settled := h.Settled(job.Key)
	select {
	case err := <-results:
		must(t, err)
	default:
		t.Fatal("job settled before its paid probe ran")
	}
	if settled.Outcome == nil || *settled.Outcome != queue.TerminalSuccess {
		t.Fatalf("unexpected outcome: %+v", settled)
	}
	if countTenant(t, s, "batch_paid_operations", owner.ID) != 1 {
		t.Fatal("paid ledger contains duplicate intents")
	}
}
