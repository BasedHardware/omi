package updatesstore

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Admission applies one reservation or operator transition to the global Beta fence.
func (d *Documents) Admission(ctx context.Context, call apix.Call, tag string, enabled *bool, now time.Time) (int64, error) {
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
		changed, refused := rules.ChangeControl(row, found, tag, enabled, now)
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

// PublishPreview retains each immutable artifact and only advances the slug on a new SHA.
func (d *Documents) PublishPreview(ctx context.Context, call apix.Call, fields map[string]any, expected *int64, now time.Time) (map[string]any, map[string]any, error) {
	if err := call.Err(); err != nil {
		return nil, nil, err
	}
	manifest, refused := normalizePreview(fields)
	if refused != nil {
		return nil, nil, refused
	}
	artifact, err := docstore.Doc(previewCollection, manifest.Slug+":"+manifest.SourceSHA)
	if err != nil {
		return nil, nil, err
	}
	pointer, err := docstore.Doc(slugCollection, manifest.Slug)
	if err != nil {
		return nil, nil, err
	}
	data := manifest.Fields()
	var result map[string]any
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		current, err := retainArtifact(tx, artifact, pointer, manifest, now)
		if err != nil {
			return err
		}
		generation, err := previewGeneration(current, expected)
		if err != nil {
			return err
		}
		if current["source_sha"] == manifest.SourceSHA {
			result = current
			return nil
		}
		if generation == math.MaxInt64 {
			return &rules.RefusalError{Refusal: rules.RefusalState, Rule: "generation_overflow"}
		}
		result = map[string]any{"slug": manifest.Slug, "source_sha": manifest.SourceSHA, "generation": generation + 1, "updated_at": now}
		return tx.Set(pointer, result)
	})
	return data, result, txErr
}

func previewGeneration(current map[string]any, expected *int64) (int64, error) {
	n, ok := pointerGeneration(current)
	if !ok {
		return 0, &rules.RefusalError{Refusal: rules.RefusalParameter, Rule: "pointer_generation"}
	}
	if expected != nil && *expected != n {
		return 0, &rules.RefusalError{Refusal: rules.RefusalGeneration, Rule: "expected_generation"}
	}
	return n, nil
}

// DelistPreview removes only the mutable pointer after a generation check.
func (d *Documents) DelistPreview(ctx context.Context, call apix.Call, slug string, expected int64) (*int64, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	pointer, err := docstore.Doc(slugCollection, slug)
	if err != nil {
		return nil, err
	}
	var generation *int64
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		generation = nil
		var current map[string]any
		found, err := tx.Get(pointer, &current)
		if err != nil || !found {
			return err
		}
		sha, ok := current["source_sha"].(string)
		if !ok || current["slug"] != slug {
			return &rules.RefusalError{Refusal: rules.RefusalState, Rule: "pointer_malformed"}
		}
		if _, refused := rules.PreviewSourceSHA(sha); refused != nil {
			return refused
		}
		n, err := previewGeneration(current, &expected)
		if err != nil {
			return err
		}
		generation = &n
		return tx.Delete(pointer)
	})
	return generation, txErr
}

func retainArtifact(tx *docstore.GlobalTx, artifact, pointer docstore.Ref, manifest rules.PreviewManifest, now time.Time) (map[string]any, error) {
	var existing, current map[string]any
	found, err := tx.Get(artifact, &existing)
	if err != nil {
		return nil, err
	}
	if _, err = tx.Get(pointer, &current); err != nil {
		return nil, err
	}
	if found {
		old, refused := normalizePreview(existing)
		if refused != nil {
			return nil, refused
		}
		if old != manifest {
			return nil, &rules.RefusalError{Refusal: rules.RefusalImmutable, Rule: "artifact_changed"}
		}
	} else {
		record := manifest.Fields()
		record["created_at"] = now
		if err = tx.Create(artifact, record); err != nil {
			return nil, err
		}
	}

	return current, nil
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
func (p *PointerCache) InvalidateStable(ctx context.Context, call apix.Call) error {
	if err := call.Err(); err != nil {
		return err
	}
	_, err := p.cache.redis.Del(ctx, p.cache.key(pointerPath(rules.MacOS, rules.Stable)))
	return err
}
