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

func TestBetaCandidateCannotCommitAcrossAPauseAndResume(t *testing.T) {
	fs := docstoretest.Open(t)
	b := newBench(t)
	docs := updatesstore.NewDocuments(fs.Store)
	pointers, setupErr := updatesstore.NewPointers(b.pointers, docs)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	registry, setupErr := updatesstore.NewRegistry(docs, pointers, fixed)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	ctx, call := t.Context(), apitest.CallForTest(t, "")
	candidate := manifest(t, nil)
	tag := candidate.ReleaseID()
	if _, err := registry.Reserve(ctx, call, tag); err != nil {
		t.Fatal(err)
	}
	if _, err := registry.SetAdmission(ctx, call, true); err != nil {
		t.Fatal(err)
	}
	captured, captureErr := registry.CaptureAdmission(ctx, call, tag)
	if captureErr != nil {
		t.Fatal(captureErr)
	}
	for _, enabled := range []bool{false, true} {
		if _, err := registry.SetAdmission(ctx, call, enabled); err != nil {
			t.Fatal(err)
		}
	}
	const desktopFeed = "github_releases_desktop"
	cachedList := "[" + string(release("v0.11.299+11299-macos")) + "]"
	b.seed(desktopFeed, cachedList)
	b.seed(desktopFeed+":lkg", cachedList)
	if _, err := registry.Admit(ctx, call, candidate, captured); err == nil {
		t.Fatal("committed with evidence captured before the fence changed")
	}
	if value, ok := b.value(desktopFeed); !ok || value != cachedList {
		t.Fatal("rejected promotion changed the live GitHub release list")
	}
	if _, found, err := registry.Release(ctx, call, tag); found || err != nil {
		t.Fatalf("stale attempt retained a manifest: found=%t, err=%v", found, err)
	}
	if _, _, found, err := docs.Read(ctx, call, rules.Beta); found || err != nil {
		t.Fatalf("stale attempt changed Beta: found=%t, err=%v", found, err)
	}
	current, err := registry.CaptureAdmission(ctx, call, tag)
	if err != nil {
		t.Fatal(err)
	}
	for _, retry := range []bool{false, true} {
		b.seed(desktopFeed, cachedList)
		receipt, err := registry.Admit(ctx, call, candidate, current)
		if err != nil || receipt.Generation != 1 || receipt.Idempotent != retry {
			t.Fatalf("admit retry=%t: %+v, %v", retry, receipt, err)
		}
		b.wantAbsent(desktopFeed)
		if value, ok := b.value(desktopFeed + ":lkg"); !ok || value != cachedList {
			t.Fatalf("admit retry=%t changed the last-known-good GitHub release list", retry)
		}
	}
	if result := pointers.Resolve(ctx, call, rules.Beta); !result.Found || result.Release.Pointer.ReleaseID != tag {
		t.Fatalf("Beta did not move to the verified candidate: %+v", result)
	}
	if _, _, found, err := docs.Read(ctx, call, rules.Stable); found || err != nil {
		t.Fatalf("Beta promotion changed Stable: found=%t, err=%v", found, err)
	}
}
