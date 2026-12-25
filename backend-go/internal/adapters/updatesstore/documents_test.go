package updatesstore_test

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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
	compatibility := contractOf(t, fields)
	compatibility["schema_version"], compatibility["app_build_number"] = int64(1), artifact.BuildNumber()
	if _, err := bench.Raw.Doc("desktop_release_manifests/"+artifact.ReleaseID()).Set(ctx, fields); err != nil {
		t.Fatal(err)
	}
	release, _, found, err := docs.Read(ctx, call, rules.Beta)
	if err != nil || !found || !release.Manifest.Equal(artifact) ||
		release.Pointer.Generation != 8 || !release.Pointer.UpdatedAt.Equal(now) {
		t.Fatalf("resolved pointer: generation=%d found=%v err=%v", release.Pointer.Generation, found, err)
	}
	pointer["generation"] = nil
	if _, err := bench.Raw.Doc("desktop_update_channels/macos-beta").Set(ctx, pointer); err != nil {
		t.Fatal(err)
	}
	if _, _, found, err := docs.Read(ctx, call, rules.Beta); found || err == nil {
		t.Fatalf("null generation accepted: found=%v err=%v", found, err)
	}

}

// The digest is Python hashlib.sha256 of the sorted, compact JSON fixture.
func TestRetainedManifestReturnsPythonDigestWithoutChangingDocument(t *testing.T) {
	bench := docstoretest.Open(t)
	docs := updatesstore.NewDocuments(bench.Store)
	b := newBench(t)
	unit, err := updates.Unit(updates.Ports{
		Registry: docs, Releases: b.lists, Pointers: resolver(t, b, &store{}), Previews: docs, Policies: docs,
		Notices: noNotice{}, Clock: fixed, Mode: updates.PointersPrimary,
	})
	if err != nil {
		t.Fatal(err)
	}
	ctx := t.Context()
	artifact := manifest(t, nil)
	ref := bench.Raw.Doc("desktop_release_manifests/" + artifact.ReleaseID())
	fields := artifact.Fields()
	fields["schema_version"], fields["build_number"] = int64(1), artifact.BuildNumber()
	compatibility := contractOf(t, fields)
	compatibility["schema_version"], compatibility["app_build_number"] = int64(1), artifact.BuildNumber()
	written, err := ref.Set(ctx, fields)
	if err != nil {
		t.Fatal(err)
	}
	for _, route := range unit.Routes {
		if route.Pattern != "/v2/desktop/releases/{release_id}" {
			continue
		}
		out, err := route.Handle(ctx, apitest.CallForTest(t, ""), apix.Input{Path: func(string) string { return " " + artifact.ReleaseID() + " " }})
		if err != nil {
			t.Fatal(err)
		}
		body, ok := out.Body.(map[string]any)
		if !ok || body["success"] != true || body["manifest_sha256"] != "a173610fa469b62519d2871c65bd4ad81acea22646bec4ef910634b98fc59354" {
			t.Fatalf("manifest response: %v", out.Body)
		}
		snapshot, err := ref.Get(ctx)
		if err != nil || !snapshot.UpdateTime.Equal(written.UpdateTime) {
			t.Fatalf("manifest changed or unavailable after lookup: %v", err)
		}
		return
	}
	t.Fatal("missing manifest lookup")
}

// Python maps preview validation errors to the same 404 as an absent preview.
func TestInvalidStoredPreviewsAreNotFound(t *testing.T) {
	bench := docstoretest.Open(t)
	docs := updatesstore.NewDocuments(bench.Store)
	ctx := t.Context()
	call := apitest.CallForTest(t, "")
	sha := strings.Repeat("a", 40)
	pointer := bench.Raw.Doc("desktop_preview_pointers/demo")
	for _, fields := range []map[string]any{
		{"slug": "other", "source_sha": sha},
		{"slug": "demo", "source_sha": sha},
	} {
		if _, err := pointer.Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
		if _, found, err := docs.Current(ctx, call, "demo"); found || err != nil {
			t.Errorf("invalid or dangling pointer: found=%v err=%v", found, err)
		}
	}
	if _, err := bench.Raw.Doc("desktop_preview_manifests/demo:"+sha).Set(ctx, map[string]any{"slug": "demo"}); err != nil {
		t.Fatal(err)
	}
	if _, found, err := docs.Immutable(ctx, call, "demo", sha); found || err != nil {
		t.Errorf("malformed manifest: found=%v err=%v", found, err)
	}
}
