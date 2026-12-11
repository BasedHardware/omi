package updatesstore_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestDesktopChannelRegistryDistinguishesMissingPointerFromMissingManifest(t *testing.T) {
	bench := docstoretest.Open(t)
	docs := updatesstore.NewDocuments(bench.Store)
	call := apitest.CallForTest(t, "")
	ctx := t.Context()

	if _, _, found, err := docs.Read(ctx, call, rules.Beta); found || err != nil {
		t.Fatalf("absent pointer: found=%v err=%v", found, err)
	}
	artifact := manifest(t, nil)
	pointer := map[string]any{"release_id": artifact.ReleaseID(), "generation": int64(8), "updated_at": now}
	if _, err := bench.Raw.Doc("desktop_update_channels/macos-beta").Set(ctx, pointer); err != nil {
		t.Fatal(err)
	}
	if _, _, found, err := docs.Read(ctx, call, rules.Beta); found || err == nil {
		t.Fatalf("dangling pointer: found=%v err=%v", found, err)
	}
	fields := artifact.Fields()
	fields["schema_version"], fields["build_number"] = int64(1), artifact.BuildNumber()
	compatibility := objectAt(t, fields, "compatibility_contract")
	compatibility["schema_version"], compatibility["app_build_number"] = int64(1), artifact.BuildNumber()
	if _, err := bench.Raw.Doc("desktop_release_manifests/"+artifact.ReleaseID()).Set(ctx, fields); err != nil {
		t.Fatal(err)
	}
	release, _, found, err := docs.Read(ctx, call, rules.Beta)
	if err != nil || !found || !release.Manifest.Equal(artifact) ||
		release.Pointer.Generation != 8 || !release.Pointer.UpdatedAt.Equal(now) {
		t.Fatalf("resolved pointer: generation=%d found=%v err=%v", release.Pointer.Generation, found, err)
	}
}
