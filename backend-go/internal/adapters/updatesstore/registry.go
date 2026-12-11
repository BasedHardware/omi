package updatesstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	manifestsCollection = "desktop_release_manifests"
	channelsCollection  = "desktop_update_channels"
	controlCollection   = "desktop_beta_admission"
	auditsCollection    = "desktop_beta_breakglass_audits"
	previewCollection   = "desktop_preview_manifests"
	slugCollection      = "desktop_preview_pointers"
)

// Registry is the global release writer and its post-commit cache projection.
type Registry struct {
	docs     *Documents
	pointers *Pointers
	clock    clock.Clock
}

// NewRegistry shares the reader and pointer cache with the public update routes.
func NewRegistry(docs *Documents, pointers *Pointers, c clock.Clock) (*Registry, error) {
	if docs == nil || docs.store == nil || pointers == nil || c == nil {
		return nil, errors.New("updatesstore: documents, pointers and a clock are required")
	}
	return &Registry{docs: docs, pointers: pointers, clock: c}, nil
}

func (r *Registry) tx(ctx context.Context, call apix.Call, fn func(*docstore.GlobalTx) error) error {
	if err := call.Err(); err != nil {
		return err
	}
	return r.docs.store.Global(ctx, fn)
}

func refusal(reason rules.Refusal, rule string) error {
	return &rules.RefusalError{Refusal: reason, Rule: rule}
}

func txRead(tx *docstore.GlobalTx, ref docstore.Ref) (map[string]any, bool, error) {
	var fields map[string]any
	found, err := tx.Get(ref, &fields)
	return fields, found, err
}

func txManifest(tx *docstore.GlobalTx, ref docstore.Ref) (rules.Manifest, bool, error) {
	fields, found, err := txRead(tx, ref)
	if err != nil || !found {
		return rules.Manifest{}, found, err
	}
	manifest, refused := rules.ValidateManifest(fields)
	if refused != nil {
		return rules.Manifest{}, false, refused
	}
	return manifest, true, nil
}

func sameManifest(existing, incoming rules.Manifest) error {
	if !existing.Equal(incoming) {
		return refusal(rules.RefusalImmutable, "manifest_collision")
	}
	return nil
}

// Register makes one immutable manifest durable, including concurrent exact retries.
func (r *Registry) Register(ctx context.Context, call apix.Call, manifest rules.Manifest) error {
	ref, err := docstore.Doc(manifestsCollection, manifest.ReleaseID())
	if err != nil {
		return err
	}
	return r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		existing, found, err := txManifest(tx, ref)
		switch {
		case err != nil:
			return err
		case found:
			return sameManifest(existing, manifest)
		default:
			return tx.Create(ref, manifest.Fields())
		}
	})
}

// Release reads a retained immutable release by id.
func (r *Registry) Release(ctx context.Context, call apix.Call, id string) (rules.Manifest, bool, error) {
	fields, found, err := r.docs.read(ctx, call, manifestsCollection, id)
	if err != nil || !found {
		return rules.Manifest{}, found, err
	}
	m, refused := rules.ValidateManifest(fields)
	if refused != nil {
		return rules.Manifest{}, false, refused
	}
	if m.ReleaseID() != id {
		return rules.Manifest{}, false, errors.New("release document identity mismatch")
	}
	return m, true, nil
}

func storedPointer(fields map[string]any, found bool) rules.StoredPointer {
	return rules.StoredPointer{
		Exists: found, ReleaseID: fields["release_id"], Generation: fields["generation"], BuildNumber: fields["build_number"],
	}
}

func pointerFields(p rules.Pointer) map[string]any {
	fields := map[string]any{
		"platform": string(p.Platform), "channel": string(p.Channel), "release_id": p.ReleaseID,
		"version": p.Version, "build_number": p.BuildNumber, "generation": p.Generation, "updated_at": p.UpdatedAt,
	}
	if p.Serving != nil {
		desktop, api := p.Serving.Desktop, p.Serving.API
		fields["serving_backends"] = map[string]any{
			"captured_at": p.Serving.CapturedAt,
			"desktop_backend": map[string]any{
				"release_sha": nullableText(desktop.ReleaseSHA), "release_channel": nullableText(desktop.ReleaseChannel),
				"chat_contract_version": nullableText(desktop.ChatContractVersion), "health_url": desktop.HealthURL,
			},
			"api_backend": map[string]any{
				"release_sha": nullableText(api.ReleaseSHA), "health_url": api.HealthURL,
			},
		}
	}
	return fields
}

func nullableText(text rules.Text) any {
	if text.Set {
		return text.Value
	}
	return nil
}

// publishPointer refreshes both cached copies after commit. The durable write is the
// success boundary. If Redis is down, an exact retry will try to repair the projection.
func (r *Registry) publishPointer(ctx context.Context, call apix.Call, channel rules.Channel, m rules.Manifest, fields map[string]any) {
	generation, ok := pointerGeneration(fields)
	if !ok {
		return
	}
	at, ok := fields["updated_at"].(time.Time)
	if !ok {
		return
	}
	release := rules.PointerRelease{Pointer: rules.Pointer{
		Platform: m.Platform(), Channel: channel, ReleaseID: m.ReleaseID(), Version: m.Version(),
		BuildNumber: m.BuildNumber(), Generation: generation, UpdatedAt: at,
	}, Manifest: m}
	if err := r.pointers.Committed(ctx, call, release, fields["serving_backends"]); err != nil && call.Err() != nil {
		r.pointers.cache.observe(EventCacheWriteFailed)
	}
}

// Promote atomically advances or repoints the stable pointer.
func (r *Registry) Promote(ctx context.Context, call apix.Call, move rules.Move) (map[string]any, error) {
	if refused := rules.CheckStablePromotion(move); refused != nil {
		return nil, refused
	}
	manifestRef, err := docstore.Doc(manifestsCollection, move.ReleaseID)
	if err != nil {
		return nil, refusal(rules.RefusalParameter, "release_id_form")
	}
	pointerRef, err := docstore.Doc(channelsCollection, "macos-stable")
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	var manifest rules.Manifest
	err = r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		m, found, readErr := txManifest(tx, manifestRef)
		if readErr != nil {
			return readErr
		}
		if !found {
			return refusal(rules.RefusalPrecondition, "manifest_absent")
		}
		if m.ReleaseID() != move.ReleaseID {
			return refusal(rules.RefusalState, "manifest_identity")
		}
		manifest = m
		current, found, readErr := txRead(tx, pointerRef)
		if readErr != nil {
			return readErr
		}
		pointer, changed, refused := rules.BuildPointer(storedPointer(current, found), m, move, r.clock.Now())
		if refused != nil {
			return refused
		}
		if !changed {
			fields = current
			return nil
		}
		fields = pointerFields(pointer)
		return tx.Set(pointerRef, fields)
	})
	if err == nil {
		r.publishPointer(ctx, call, rules.Stable, manifest, fields)
	}
	return fields, err
}
