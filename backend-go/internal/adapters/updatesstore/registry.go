package updatesstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	manifestsCollection = "desktop_release_manifests"
	channelsCollection  = "desktop_update_channels"
	previewCollection   = "desktop_preview_manifests"
	slugCollection      = "desktop_preview_pointers"
)

// Release reads a retained immutable release by id.
func (d *Documents) Release(ctx context.Context, call apix.Call, id string) (rules.Manifest, bool, error) {
	fields, found, err := d.read(ctx, call, manifestsCollection, id)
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
