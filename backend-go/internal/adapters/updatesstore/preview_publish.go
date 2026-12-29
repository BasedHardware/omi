package updatesstore

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func previewVersion(row map[string]any, expected *int64) (int64, error) {
	n, ok := pointerGeneration(row)
	if !ok {
		return 0, &rules.RefusalError{Refusal: rules.RefusalParameter, Rule: "pointer_generation"}
	}
	if expected != nil && *expected != n {
		return 0, &rules.RefusalError{Refusal: rules.RefusalGeneration, Rule: "expected_generation"}
	}
	return n, nil
}

// PublishPreview retains the first copy of an artifact and moves its slug atomically.
func (d *Documents) PublishPreview(ctx context.Context, c apix.Call, fields map[string]any, expected *int64, now time.Time) (rules.PreviewManifest, map[string]any, error) {
	var result map[string]any
	m, refused := normalizePreview(fields)
	if refused != nil {
		return m, nil, refused
	}
	if err := c.Err(); err != nil {
		return m, nil, err
	}
	artifact, err := docstore.Doc(previewCollection, m.Slug+":"+m.SourceSHA)
	if err != nil {
		return m, nil, err
	}
	slug, err := docstore.Doc(slugCollection, m.Slug)
	if err != nil {
		return m, nil, err
	}
	err = d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		var stored, current map[string]any
		found, e := tx.Get(artifact, &stored)
		if e != nil {
			return e
		}
		if _, e = tx.Get(slug, &current); e != nil {
			return e
		}
		if e = keepPreview(tx, artifact, m, stored, found, now); e != nil {
			return e
		}
		generation, e := previewVersion(current, expected)
		if e != nil {
			return e
		}
		if current["source_sha"] == m.SourceSHA {
			result = current
			return nil
		}
		if generation == math.MaxInt64 {
			return &rules.RefusalError{Refusal: rules.RefusalState, Rule: "generation_overflow"}
		}
		result = map[string]any{"generation": generation + 1, "slug": m.Slug, "updated_at": now, "source_sha": m.SourceSHA}
		return tx.Set(slug, result)
	})
	return m, result, err
}

// DelistPreview deletes only the requested generation of the mutable slug.
func (d *Documents) DelistPreview(ctx context.Context, c apix.Call, slug string, expected int64) (*int64, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	ref, err := docstore.Doc(slugCollection, slug)
	if err != nil {
		return nil, err
	}
	var removed *int64
	err = d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		removed = nil
		var current map[string]any
		found, e := tx.Get(ref, &current)
		if e != nil || !found {
			return e
		}
		sha, ok := current["source_sha"].(string)
		if !ok || current["slug"] != slug {
			return &rules.RefusalError{Refusal: rules.RefusalState, Rule: "preview_pointer"}
		}
		if _, invalid := rules.PreviewSourceSHA(sha); invalid != nil {
			return invalid
		}
		generation, e := previewVersion(current, &expected)
		if e != nil {
			return e
		}
		removed = &generation
		return tx.Delete(ref)
	})
	return removed, err
}

func keepPreview(tx *docstore.GlobalTx, artifact docstore.Ref, m rules.PreviewManifest, stored map[string]any, found bool, now time.Time) error {
	if found {
		old, invalid := normalizePreview(stored)
		if invalid != nil {
			return invalid
		}
		if old != m {
			return &rules.RefusalError{Refusal: rules.RefusalImmutable, Rule: "preview_artifact"}
		}
		return nil
	}
	record := m.Fields()
	record["created_at"] = now
	return tx.Create(artifact, record)
}
