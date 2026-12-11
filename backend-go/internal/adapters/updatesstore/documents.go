package updatesstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Documents reads the public desktop update registry.
type Documents struct {
	store *docstore.Store
}

// NewDocuments returns a reader for public update documents.
func NewDocuments(store *docstore.Store) *Documents {
	return &Documents{store: store}
}

func (d *Documents) read(ctx context.Context, call apix.Call, collection, id string) (map[string]any, bool, error) {
	if err := call.Err(); err != nil {
		return nil, false, err
	}
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		return nil, false, err
	}
	var fields map[string]any
	found, err := d.store.ReadGlobal(ctx, ref, &fields)
	return fields, found, err
}

// Document reads the current update policy.
func (d *Documents) Document(ctx context.Context, call apix.Call) (map[string]any, bool, error) {
	return d.read(ctx, call, "desktop_update_policy", "current")
}

// Read resolves a macOS channel pointer to its validated immutable manifest.
func (d *Documents) Read(ctx context.Context, call apix.Call, channel rules.Channel) (rules.PointerRelease, any, bool, error) {
	var release rules.PointerRelease
	pointer, found, err := d.read(ctx, call, channelsCollection, "macos-"+string(channel))
	if err != nil || !found {
		return release, nil, false, err
	}
	id, hasID := pointer["release_id"].(string)
	generation, valid := pointerGeneration(pointer)
	if !hasID || id == "" || !valid {
		return release, nil, false, errors.New("invalid desktop channel pointer")
	}
	fields, found, err := d.read(ctx, call, manifestsCollection, id)
	if err != nil {
		return release, nil, false, err
	}
	if !found {
		return release, nil, false, errors.New("desktop channel manifest missing")
	}
	manifest, refusal := rules.ValidateManifest(fields)
	if refusal != nil {
		return release, nil, false, refusal
	}
	if manifest.Platform() != rules.MacOS || manifest.ReleaseID() != id {
		return release, nil, false, errors.New("desktop channel manifest identity mismatch")
	}
	release = rules.PointerRelease{Pointer: rules.Pointer{
		Platform: rules.MacOS, Channel: channel, ReleaseID: id, Version: manifest.Version(),
		BuildNumber: manifest.BuildNumber(), Generation: generation,
	}, Manifest: manifest}
	if updatedAt, ok := pointer["updated_at"].(time.Time); ok {
		release.Pointer.UpdatedAt = updatedAt
	}
	return release, pointer["serving_backends"], true, nil
}

// Immutable reads a preview artifact by its registry key.
func (d *Documents) Immutable(ctx context.Context, call apix.Call, slug, sourceSHA string) (rules.PreviewManifest, bool, error) {
	fields, found, err := d.read(ctx, call, previewCollection, slug+":"+sourceSHA)
	if err != nil || !found {
		return rules.PreviewManifest{}, found, err
	}
	manifest, refusal := normalizePreview(fields)
	if refusal != nil {
		return rules.PreviewManifest{}, false, refusal
	}
	if manifest.Slug != slug || manifest.SourceSHA != sourceSHA {
		return rules.PreviewManifest{}, false, errors.New("preview manifest identity mismatch")
	}
	return manifest, true, nil
}

// Current reads the preview currently selected for a slug.
func (d *Documents) Current(ctx context.Context, call apix.Call, slug string) (rules.PreviewManifest, bool, error) {
	pointer, found, err := d.read(ctx, call, slugCollection, slug)
	if err != nil || !found {
		return rules.PreviewManifest{}, found, err
	}
	sourceSHA, refusal := rules.PreviewSourceSHA(pointer["source_sha"])
	_, valid := pointerGeneration(pointer)
	if pointer["slug"] != slug || refusal != nil || !valid {
		return rules.PreviewManifest{}, false, errors.New("invalid preview pointer")
	}
	manifest, found, err := d.Immutable(ctx, call, slug, sourceSHA)
	if err == nil && !found {
		err = errors.New("preview pointer manifest missing")
	}
	return manifest, found, err
}

func pointerGeneration(pointer map[string]any) (int64, bool) {
	raw, exists := pointer["generation"]
	if !exists {
		return 0, true
	}
	return rules.Generation(raw)
}

func normalizePreview(fields map[string]any) (rules.PreviewManifest, *rules.RefusalError) {
	return rules.NormalizePreview(fields, func(name string) string {
		return rules.PreviewIdentity(sha256.Sum256([]byte(name)))
	})
}
