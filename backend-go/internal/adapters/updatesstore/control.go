package updatesstore

import (
	"context"

	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Admission applies an operator transition to the global Beta fence.
func (d *Documents) Admission(ctx context.Context, call apix.Call, enabled bool, now time.Time) (int64, error) {
	if err := call.Err(); err != nil {
		return 0, err
	}
	ref, err := docstore.Doc("desktop_beta_admission", "control")
	if err != nil {
		return 0, err
	}
	var generation int64
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		row := map[string]any{}
		found, err := tx.Get(ref, &row)
		if err != nil {
			return err
		}
		changed, refused := rules.SetAdmission(row, found, enabled, now)
		if refused != nil {
			return refused
		}
		generation, _ = rules.Generation(row["control_generation"])
		if !changed {
			return nil
		}
		return tx.Set(ref, row)
	})
	return generation, txErr
}

// PromoteStable reads both records in a single serializable transaction.
func (d *Documents) PromoteStable(ctx context.Context, call apix.Call, change rules.StableChange, now time.Time) (map[string]any, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	ref, err := docstore.Doc(manifestsCollection, change.ReleaseID)
	if err != nil {
		return nil, &rules.RefusalError{Refusal: rules.RefusalParameter, Rule: "release_id"}
	}
	pointer, err := docstore.Doc(channelsCollection, "macos-stable")
	if err != nil {
		return nil, err
	}
	var result map[string]any
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		var raw, current map[string]any
		found, err := tx.Get(ref, &raw)
		if err != nil {
			return err
		}
		if !found {
			return &rules.RefusalError{Refusal: rules.RefusalPrecondition, Rule: "missing_manifest"}
		}
		m, refused := rules.ValidateManifest(raw)
		if refused != nil {
			return refused
		}
		if _, err = tx.Get(pointer, &current); err != nil {
			return err
		}
		var changed bool
		result, changed, refused = change.Next(current, m, now)
		if refused != nil {
			return refused
		}
		if !changed {
			return nil
		}
		return tx.Set(pointer, result)
	})
	return result, txErr
}

// InvalidateStable preserves the fallback copy and the independent Beta channel.
func (p *PointerCache) InvalidateStable(ctx context.Context, call apix.Call) {
	p.invalidate(ctx, call, pointerPath(rules.MacOS, rules.Stable))
}

// Each post-commit deletion is independent. A miss can be repaired on retry.
func (p *PointerCache) invalidate(ctx context.Context, call apix.Call, path string) {
	if call.Err() != nil {
		return
	}
	if _, err := p.cache.redis.Del(ctx, p.cache.key(path)); err != nil {
		p.observe(EventCacheWriteFailed)
	}
}
