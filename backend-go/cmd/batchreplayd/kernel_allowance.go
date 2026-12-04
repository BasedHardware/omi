package main

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (k *kernel) replayNow() time.Time { return k.wallStart.Add(k.Elapsed()) }

func (k *kernel) observeEntitlement(ctx context.Context, step batchstub.Step) error {
	uid := k.Owners()[step.Owner]
	if uid == "" || step.Generation <= 0 {
		return queue.ErrState
	}
	k.ObserveFunding(step.Owner, step.Generation, step.Exhausted)
	if !k.seeded[uid] || k.erased[uid] {
		return nil
	}
	return k.settleAllowance(ctx, uid, &queue.EntitlementSnapshot{
		Generation: step.Generation, Exhausted: step.Exhausted,
	})
}

func (k *kernel) settleAllowance(ctx context.Context, uid string, snapshot *queue.EntitlementSnapshot) error {
	var transitions []batchstore.AllowanceTransition
	err := k.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		var grant int64
		if snapshot != nil {
			if err := scope.ObserveEntitlement(ctx, *snapshot); err != nil {
				return err
			}
			if !snapshot.Exhausted {
				grant = snapshot.Generation
			}
		}
		var err error
		transitions, err = k.store.SettleAllowance(ctx, scope.Admitting(), batch.Owner{ID: uid, Epoch: 1}, grant, k.replayNow())
		return err
	})
	if err != nil {
		return err
	}
	for _, transition := range transitions {
		boundary, disposition := "allowance_release", "released"
		if transition.State == rules.ExpiredUnfunded {
			boundary, disposition = "expire", "expired_unfunded"
		}
		k.Emit(uid, "unit", transition.SegmentID, boundary, disposition, nil, nil)
	}
	return nil
}
