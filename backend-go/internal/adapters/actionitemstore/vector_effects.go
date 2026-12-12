package actionitemstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// VectorChange is an item to upsert or remove from the derived index.
type VectorChange = actionitems.VectorChange

// VectorIndex applies a batch using the job's stable operation identity.
type VectorIndex interface {
	Reconcile(context.Context, queue.Guarded, []VectorChange) error
}

const (
	// VectorEffectFailed covers invalid job input and unsuccessful reconciliation.
	VectorEffectFailed queue.Cause = "action_item_vector_failed"
	// VectorEffectUnsealed defers a job still waiting for its write.
	VectorEffectUnsealed queue.Cause = "action_item_effect_unsealed"
	// VectorEffectErasing holds work while account erasure owns the row.
	VectorEffectErasing queue.Cause = "action_item_effect_erasing"
)

// VectorEffects is the vector part of the effects worker. Other effects have
// their own adapters and must be wired before a production worker serves this kind.
type VectorEffects struct {
	Docs  *docstore.Store
	Clock clock.Clock
	Index VectorIndex
}

// Work reconciles the vector references on a claimed effects job.
func (v VectorEffects) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	job := run.Job()
	var meta EffectsMeta
	if err := json.Unmarshal(job.Meta, &meta); err != nil || meta.AdmittedAt.IsZero() {
		return queue.Fail(VectorEffectFailed)
	}
	if delay := meta.AdmittedAt.Add(EffectsSettleAfter).Sub(v.Clock.Now()); job.Initializing && delay > 0 {
		return queue.Yield(VectorEffectUnsealed, delay)
	}
	if !slices.Contains(meta.Effects, string(rules.EffectVector)) {
		return queue.Done()
	}
	err := run.Guard(ctx, func(ctx context.Context, guard queue.Guarded) error {
		changes, err := v.changes(ctx, guard, meta)
		if err != nil || len(changes) == 0 {
			return err
		}
		return v.Index.Reconcile(ctx, guard, changes)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return queue.Hold(VectorEffectErasing, time.Minute)
	}
	if err != nil {
		return queue.FromError(err, VectorEffectFailed)
	}
	return queue.Done()
}

func (v VectorEffects) changes(ctx context.Context, guard queue.Guarded, meta EffectsMeta) ([]VectorChange, error) {
	ids := meta.IDs
	if len(meta.VectorIDs) > 0 {
		ids = meta.VectorIDs
	}
	changes := make([]VectorChange, 0, len(ids))
	err := v.Docs.ReadTenant(ctx, guard, func(tx docstore.TenantReadTx) error {
		changes = changes[:0]
		for _, id := range ids {
			fields, found, err := getItem(tx.Get, id)
			if err != nil {
				return err
			}
			deleted := !found || fields.Deleted()
			if len(meta.VectorIDs) > 0 && (deleted || fields.Locked()) {
				continue
			}
			changes = append(changes, VectorChange{ID: id, Description: fields.Text(rules.FieldDescription), Delete: deleted})
		}
		return nil
	})
	return changes, err
}
