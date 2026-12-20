package pushdcustody

import (
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Python cohort_bucket with salt canonical-regional-raw-live and 64 bits
// gives 21.662425403398537 and 40.872166833814326 for these two fixtures.
func TestPythonRegionalCohort(t *testing.T) {
	t.Parallel()
	_, w := writer(t, &fence{})
	w.RegionalBucket = "regional"
	for _, tc := range []struct {
		uid     string
		percent float64
		want    string
	}{
		{"fixture-0", 25, "regional"},
		{"fixture-2", 25, "private-bucket"},
		{"fixture-0", 21.662425403398537, "private-bucket"},
		{"fixture-0", 21.66242540339854, "regional"},
	} {
		w.RegionalPercent = tc.percent
		got, err := w.chooseBucket(t.Context(), tc.uid, "missing")
		if err != nil || got != tc.want {
			t.Errorf("percent %v: got %q, %v, want %q", tc.percent, got, err, tc.want)
		}
	}
}

// Python archive_capture_bytes and raw_live_routes.route_ref for window(t, "conv-1").
func TestRegionalReservationSurvivesRollbackAndPinsPublishedGenerations(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	b := docstoretest.Open(t)
	store, w := writer(t, &fence{docs: b.Store})
	w.RegionalBucket, w.RegionalPercent = "regional", 25
	sealed := window(t, "conv-1")
	const name = "fixture-0/conv-1/481611/0/0123abcd/3/4bf98a82e071ffe8e296b626c889c595ff58aa50c580a7986510a51db580d6ad.bin.enc"
	ref := b.Raw.Doc("users/fixture-0/raw_live_routes/4f5f529348b9917c3b28703892866e926b00730216d37834f8f029e6cf6ca851")
	store.failManifest = true
	if _, err := w.Commit(ctx, "fixture-0", true, sealed); !errors.Is(err, ErrStorage) {
		t.Fatalf("failed manifest: %v", err)
	}
	row, err := ref.Get(ctx)
	if err != nil || row.Data()["bucket"] != "regional" || row.Data()["published_for"] != nil || row.Data()["receipt"] != nil {
		t.Fatalf("expected unpublished reservation, err=%v", err)
	}
	store.mu.Lock()
	store.failManifest = false
	store.mu.Unlock()
	w.RegionalPercent = 0
	got, err := w.Commit(ctx, "fixture-0", true, sealed)
	if err != nil || got.Bucket != "regional" || got.Path != "raw-live/"+name || got.ManifestPath != "audio-outbox/"+name {
		t.Fatalf("regional path or bucket mismatch after rollback, err=%v", err)
	}
	for _, path := range []string{got.Path, got.ManifestPath} {
		obj, ok := store.get(path)
		if !ok || !strings.Contains(obj.bucket, "/b/regional/o") {
			t.Fatal("object not stored in regional bucket")
		}
	}
	row, err = ref.Get(ctx)
	if err != nil || row.Data()["published_for"] != "conv-1" {
		t.Fatalf("missing publication, err=%v", err)
	}
	receipt, ok := row.Data()["receipt"].(map[string]any)
	if !ok || len(receipt) != 12 || receipt["manifest_path"] != got.ManifestPath || receipt["generation"] != got.Generation ||
		receipt["manifest_generation"] != got.ManifestGeneration || receipt["sample_rate"] != int64(16000) {
		t.Fatal("wrong Python receipt shape or generations")
	}
	retry, err := w.Commit(ctx, "fixture-0", true, sealed)
	if err != nil || retry != got {
		t.Fatalf("receipt changed on retry, err=%v", err)
	}
	store.mu.Lock()
	pinned := store.pinnedReads
	delete(store.objects, got.ManifestPath)
	store.mu.Unlock()
	if pinned != 2 {
		t.Fatalf("pinned reads = %d, want 2", pinned)
	}
	if _, err := w.Commit(ctx, "fixture-0", true, sealed); !errors.Is(err, ErrStorage) {
		t.Fatalf("missing pinned manifest: %v", err)
	}
	if _, err := w.Commit(ctx, "fixture-0", false, sealed); !errors.Is(err, ErrCollision) {
		t.Fatalf("changed protection: %v", err)
	}
	if n, _, _ := store.counts(); n != 4 {
		t.Fatal("published retry attempted a replacement upload")
	}
}

func TestRegionalRolloutKeepsPreReservationMediaPrivate(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	_, w := writer(t, &fence{docs: b.Store})
	sealed := window(t, "conv-1")
	prior, err := w.Commit(t.Context(), "fixture-0", false, sealed)
	if err != nil {
		t.Fatal(err)
	}
	w.RegionalBucket, w.RegionalPercent = "regional", 100
	if got, retryErr := w.Commit(t.Context(), "fixture-0", false, sealed); retryErr != nil || got != prior {
		t.Fatalf("private retry changed, err=%v", retryErr)
	}
	unlinked, err := w.Commit(t.Context(), "fixture-0", false, window(t, ""))
	if err != nil || unlinked.Bucket != w.Bucket {
		t.Fatalf("unlinked window routed, err=%v", err)
	}
}

func TestRegionalFramesRequireConsistentGap(t *testing.T) {
	t.Parallel()
	win := window(t, "conv-1").Window()
	win.Frames[1].Start++
	if validTimeline(win) {
		t.Fatal("accepted unmarked gap")
	}
	win.Frames[1].GapBefore = true
	if !validTimeline(win) {
		t.Fatal("refused marked gap")
	}
	win.Frames[1].Start -= 2
	if validTimeline(win) {
		t.Fatal("accepted overlap")
	}
}

func TestPublicationChecksBothPendingGenerations(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	b := docstoretest.Open(t)
	_, w := writer(t, &fence{docs: b.Store})
	w.RegionalBucket, w.RegionalPercent = "regional", 100
	receipt := pushd.Receipt{Bucket: "regional", Path: "raw-live/u/a/m.bin", Generation: "17", ManifestPath: "audio-outbox/u/a/m.bin", ManifestGeneration: "19", ConversationID: "a"}
	r, err := w.reserve(ctx, "u", "a", receipt.Path)
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{pushd.CustodyEraseKey("regional", receipt.Path, "17"), pushd.CustodyEraseKey("regional", receipt.ManifestPath, "19")} {
		ref := b.Raw.Doc("custody_erase_owners/u/pending_custody_erases/" + key)
		if _, err = ref.Set(ctx, map[string]any{"generation": int64(17)}); err != nil {
			t.Fatal(err)
		}
		if err = w.publish(ctx, "u", r, receipt); !errors.Is(err, ErrCollision) {
			t.Fatalf("published pending generation: %v", err)
		}
		if _, err = ref.Delete(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if err = w.publish(ctx, "u", r, receipt); err != nil {
		t.Fatal(err)
	}
}
