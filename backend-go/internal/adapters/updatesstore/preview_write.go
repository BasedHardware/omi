package updatesstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Publish retains one immutable artifact and moves the slug pointer in one transaction.
func (r *Registry) Publish(ctx context.Context, call apix.Call, manifest rules.PreviewManifest, expected *int64) (map[string]any, error) {
	manifestRef, err := docstore.Doc(previewCollection, manifest.Slug+":"+manifest.SourceSHA)
	if err != nil {
		return nil, err
	}
	pointerRef, err := docstore.Doc(slugCollection, manifest.Slug)
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	err = r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		var txErr error
		fields, txErr = writePreview(tx, manifestRef, pointerRef, manifest, expected, r.clock.Now())
		return txErr
	})
	return fields, err
}

func writePreview(tx *docstore.GlobalTx, manifestRef, pointerRef docstore.Ref, manifest rules.PreviewManifest, expected *int64, now time.Time) (map[string]any, error) {
	existing, manifestFound, err := txRead(tx, manifestRef)
	if err != nil {
		return nil, err
	}
	current, pointerFound, err := txRead(tx, pointerRef)
	if err != nil {
		return nil, err
	}
	if manifestFound {
		old, refused := normalizePreview(existing)
		if refused != nil {
			return nil, refused
		}
		if old != manifest {
			return nil, refusal(rules.RefusalImmutable, "preview_collision")
		}
	}
	pointer, changed, refused := rules.AdvancePreview(storedPreview(current, pointerFound), manifest, expected, now)
	if refused != nil {
		return nil, refused
	}
	if !manifestFound {
		record := manifest.Fields()
		record["created_at"] = now
		if err := tx.Create(manifestRef, record); err != nil {
			return nil, err
		}
	}
	if !changed {
		return current, nil
	}
	fields := map[string]any{
		"slug": pointer.Slug, "source_sha": pointer.SourceSHA, "generation": pointer.Generation, "updated_at": pointer.UpdatedAt,
	}
	return fields, tx.Set(pointerRef, fields)
}

func storedPreview(fields map[string]any, found bool) rules.StoredPreviewPointer {
	return rules.StoredPreviewPointer{
		Exists: found, Slug: fields["slug"], SourceSHA: fields["source_sha"], Generation: fields["generation"],
	}
}

// Delist compares and removes the pointer while retaining all preview artifacts.
func (r *Registry) Delist(ctx context.Context, call apix.Call, slug string, expected int64) (*int64, error) {
	ref, err := docstore.Doc(slugCollection, slug)
	if err != nil {
		return nil, err
	}
	var generation *int64
	err = r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		generation = nil
		fields, found, readErr := txRead(tx, ref)
		if readErr != nil || !found {
			return readErr
		}
		removed, refused := rules.DelistPreview(storedPreview(fields, found), slug, expected)
		if refused != nil {
			return refused
		}
		generation = &removed
		return tx.Delete(ref)
	})
	return generation, err
}
