package updatesstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// store supplies controlled pointer reads for the Redis fallback tests.
type store struct {
	mu      sync.Mutex
	release *rules.PointerRelease
	err     error
	reads   int
}

func (s *store) Read(context.Context, apix.Call, rules.Channel) (rules.PointerRelease, any, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.reads++
	if s.err != nil {
		return rules.PointerRelease{}, nil, false, s.err
	}
	if s.release == nil {
		return rules.PointerRelease{}, nil, false, nil
	}
	return *s.release, nil, true, nil
}

func (s *store) set(release *rules.PointerRelease, err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.release, s.err = release, err
}

func resolver(t *testing.T, b *bench, s *store) *updatesstore.Pointers {
	t.Helper()
	pointers, err := updatesstore.NewPointers(b.pointers, s)
	if err != nil {
		t.Fatal(err)
	}
	return pointers
}

func older(t *testing.T) rules.Manifest {
	t.Helper()
	return manifest(t, func(raw map[string]any) {
		for _, key := range []string{"zip_url", "dmg_url"} {
			raw[key] = strings.ReplaceAll(textAt(t, raw, key), "v0.11.300+11300-macos", "v0.11.299+11299-macos")
		}
		contract := objectAt(t, raw, "compatibility_contract")
		contract["app_release_id"], contract["app_version"], contract["app_build_number"] = "v0.11.299+11299-macos", "0.11.299", number("11299")
		raw["release_id"], raw["version"], raw["build_number"] = "v0.11.299+11299-macos", "0.11.299", number("11299")
	})
}

func TestAPointerIsResolvedFromTheCacheThenTheStoreThenTheLastGoodCopy(t *testing.T) {
	b := newBench(t)
	call := apitest.CallForTest(t, "")
	s := &store{}
	pointers := resolver(t, b, s)

	// Nothing anywhere: the channel has no pointer.
	if got := pointers.Resolve(context.Background(), call, rules.Beta); got.Found || got.Miss != rules.MissAbsent {
		t.Fatalf("empty: %+v", got)
	}
	// The store has it: served from the store and remembered.
	current := pointerFor(manifest(t, nil), 8)
	s.set(&current, nil)
	got := pointers.Resolve(context.Background(), call, rules.Beta)
	if !got.Found || got.Source != rules.SourcePointer || got.Release.Pointer.Generation != 8 {
		t.Fatalf("from the store: %+v", got)
	}
	b.wantTTL(betaPath, rules.PointerLiveTTL)
	b.wantTTL(betaPath+":lkg", rules.PointerLastGoodTTL)
	// Now cached: the store is not read again.
	reads := s.reads
	got = pointers.Resolve(context.Background(), call, rules.Beta)
	if !got.Found || got.Source != rules.SourcePointerCache || s.reads != reads {
		t.Fatalf("from the cache: %+v after %d store reads", got, s.reads-reads)
	}
	// The live copy expires and the store cannot be read: the last good copy is served.
	if _, err := b.redis.Do(context.Background(), "DEL", b.key(betaPath)); err != nil {
		t.Fatal(err)
	}
	s.set(nil, errors.New("store down"))
	got = pointers.Resolve(context.Background(), call, rules.Beta)
	if !got.Found || got.Source != rules.SourcePointerLKG || got.Release.Pointer.ReleaseID != current.Pointer.ReleaseID {
		t.Fatalf("from the last good copy: %+v", got)
	}
	// No last good copy either: the miss says the pointer could not be read, not that it is absent.
	if _, err := b.redis.Do(context.Background(), "DEL", b.key(betaPath+":lkg")); err != nil {
		t.Fatal(err)
	}
	if got := pointers.Resolve(context.Background(), call, rules.Beta); got.Found || got.Miss != rules.MissInvalid {
		t.Fatalf("unreadable with no last good copy: %+v", got)
	}
}

func TestACachedPointerOlderThanOneThisProcessReadIsReadAgainNotServed(t *testing.T) {
	b := newBench(t)
	call := apitest.CallForTest(t, "")
	s := &store{}
	pointers := resolver(t, b, s)
	stale := pointerFor(manifest(t, nil), 8)
	if err := b.pointers.Remember(t.Context(), live{}, stale, nil); err != nil {
		t.Fatal(err)
	}
	stalePayload, found, err := b.redis.Get(t.Context(), b.key(betaPath))
	if err != nil || !found {
		t.Fatalf("initial cache read: found=%t, err=%v", found, err)
	}
	moved := pointerFor(older(t), 9)
	s.set(&moved, nil)
	if _, err := b.redis.Do(t.Context(), "DEL", b.key(betaPath)); err != nil {
		t.Fatal(err)
	}
	if got := pointers.Resolve(t.Context(), call, rules.Beta); got.Release.Pointer.Generation != 9 {
		t.Fatalf("first read: %+v", got)
	}
	// A legacy writer can still replace both Redis copies directly during mixed serving.
	for _, path := range []string{betaPath, betaPath + ":lkg"} {
		if _, err := b.redis.Do(t.Context(), "SET", b.key(path), stalePayload); err != nil {
			t.Fatal(err)
		}
	}
	s.set(nil, errors.New("store down"))
	if got := pointers.Resolve(t.Context(), call, rules.Beta); got.Found {
		t.Fatalf("served a pointer below the observed generation: %+v", got)
	}
	s.set(&moved, nil)
	reads := s.reads
	got := pointers.Resolve(context.Background(), call, rules.Beta)
	if !got.Found || got.Source != rules.SourcePointer || got.Release.Pointer.ReleaseID != "v0.11.299+11299-macos" || s.reads != reads+1 {
		t.Errorf("after a stale cache write: %+v, %d store reads; the release the channel left must not be served", got, s.reads-reads)
	}
}

func TestAFailedCacheRefreshIsReportedOnceAndStillServesTheStoredPointer(t *testing.T) {
	b := newBenchWithRedisDown(t)
	current := pointerFor(manifest(t, nil), 8)
	pointers := resolver(t, b, &store{release: &current})
	got := pointers.Resolve(t.Context(), apitest.CallForTest(t, ""), rules.Beta)
	if !got.Found || got.Source != rules.SourcePointer || got.Release.Pointer != current.Pointer {
		t.Fatalf("stored pointer with Redis unavailable: %+v", got)
	}
	if failures := b.events.count(updatesstore.EventCacheWriteFailed); failures != 1 {
		t.Errorf("reported %d cache write failures for one resolution, want 1", failures)
	}
}

func TestLateGoCacheWriterCannotReplaceEitherNewerCopy(t *testing.T) {
	b := newBench(t)
	old := pointerFor(manifest(t, nil), 8)
	current := pointerFor(older(t), 9)
	for _, release := range []rules.PointerRelease{current, old} {
		if err := b.pointers.Remember(t.Context(), live{}, release, nil); err != nil {
			t.Fatal(err)
		}
	}
	got, found := b.pointers.Live(t.Context(), live{}, rules.MacOS, rules.Beta)
	if !found || got.Pointer.ReleaseID != current.Pointer.ReleaseID {
		t.Fatalf("live pointer after late write: %+v", got.Pointer)
	}
	got, _, _, found = b.pointers.LastGood(t.Context(), live{}, rules.MacOS, rules.Beta)
	if !found || got.Pointer.ReleaseID != current.Pointer.ReleaseID {
		t.Fatalf("last-good pointer after late write: %+v", got.Pointer)
	}
}

func TestACommittedMoveReplacesBothCachedCopiesAndRaisesTheFloor(t *testing.T) {
	b := newBench(t)
	call := apitest.CallForTest(t, "")
	s := &store{}
	pointers := resolver(t, b, s)
	before := pointerFor(manifest(t, nil), 8)
	s.set(&before, nil)
	pointers.Resolve(context.Background(), call, rules.Beta)
	// This process commits a rollback to the older release.
	after := pointerFor(older(t), 9)
	if err := pointers.Committed(context.Background(), call, after, nil); err != nil {
		t.Fatal(err)
	}
	// The store then becomes unreadable and the live copy expires: what is left must be the new release.
	s.set(nil, errors.New("store down"))
	if got := pointers.Resolve(context.Background(), call, rules.Beta); got.Source != rules.SourcePointerCache || got.Release.Pointer.Generation != 9 {
		t.Errorf("live copy after the move: %+v", got)
	}
	if _, err := b.redis.Do(context.Background(), "DEL", b.key(betaPath)); err != nil {
		t.Fatal(err)
	}
	got := pointers.Resolve(context.Background(), call, rules.Beta)
	if got.Source != rules.SourcePointerLKG || got.Release.Pointer.ReleaseID != "v0.11.299+11299-macos" {
		t.Errorf("last good copy after the move: %+v; it must not name the release that was rolled back", got)
	}
}

type unusedRegistry struct {
	updates.Registry
	updates.BetaRegistry
	updates.Evidence
}

func TestTheUnitServesFirmwareThroughTheRealCacheAndSaysAskAgainWhenItCannot(t *testing.T) {
	b := newBench(t)
	s := &store{}
	unit, err := updates.Unit(updates.Ports{
		Registry: unusedRegistry{}, Beta: unusedRegistry{}, Evidence: unusedRegistry{}, Releases: b.lists, Pointers: resolver(t, b, s), Previews: noPreviews{}, Policies: noPolicy{}, Notices: noNotice{},
		Clock: fixed, Mode: updates.PointersPrimary,
	})
	if err != nil {
		t.Fatal(err)
	}
	stable := func() (apix.Output, error) {
		for _, route := range unit.Routes {
			if route.Pattern == "/v2/firmware/stable" {
				return route.Handle(context.Background(), apitest.CallForTest(t, ""), apix.Input{
					Path: func(string) string { return "" }, Header: func(string) string { return "" },
					Query: func(name string) []string {
						if name == "device_model" {
							return []string{"Omi CV 1"}
						}
						return nil
					},
				})
			}
		}
		t.Fatal("no stable firmware route")
		return apix.Output{}, nil
	}
	// GitHub is down and nothing is cached: ask again, never "no firmware".
	b.github.refresh = rules.Refresh{Outcome: rules.FetchFailed, Cause: rules.CauseTransport}
	_, err = stable()
	var refused *apix.Error
	if !errors.As(err, &refused) || refused.Status != 503 || refused.Reason != updates.ReasonReleasesUnavailable || refused.Header["Retry-After"] != "60" {
		t.Fatalf("GitHub down, no cache: %v", err)
	}
	// A list cached by Python is served without asking GitHub.
	asks := b.github.asks()
	b.seed("github_releases_omi", `[{"tag_name": "Omi_CV1_v3.0.21", "draft": false, "prerelease": false, `+
		`"published_at": "2026-12-01T10:00:00Z", "body": "<!-- KEY_VALUE_START\nrelease_firmware_version: v3.0.21\nKEY_VALUE_END -->", `+
		`"assets": [{"name": "cv1-ota.zip", "browser_download_url": "https://example.test/cv1-ota.zip"}]}]`)
	out, err := stable()
	if err != nil || b.github.asks() != asks {
		t.Fatalf("cached list: %v after %d asks", err, b.github.asks()-asks)
	}
	if wire, marshalErr := json.Marshal(out.Body); marshalErr != nil || !strings.Contains(string(wire), `"zip_url":"https://example.test/cv1-ota.zip"`) ||
		!strings.Contains(string(wire), `"version":"v3.0.21"`) {
		t.Errorf("served %s (%v)", wire, marshalErr)
	}
	// The admin route clears the live copies through the same store.
	b.seed("github_releases_desktop", `[]`)
	for _, route := range unit.Routes {
		if route.Pattern != "/v2/desktop/clear-cache" {
			continue
		}
		if _, err := route.Handle(context.Background(), apitest.CallForTest(t, ""), apix.Input{}); err != nil {
			t.Fatal(err)
		}
	}
	b.wantAbsent("github_releases_desktop")
	if _, ok := b.value("github_releases_omi"); !ok {
		t.Error("clearing the desktop cache removed the firmware list")
	}
}

type noPreviews struct{}

func (noPreviews) Current(context.Context, apix.Call, string) (rules.PreviewManifest, bool, error) {
	return rules.PreviewManifest{}, false, nil
}

func (noPreviews) Immutable(context.Context, apix.Call, string, string) (rules.PreviewManifest, bool, error) {
	return rules.PreviewManifest{}, false, nil
}

type noPolicy struct{}

func (noPolicy) Document(context.Context, apix.Call) (map[string]any, bool, error) {
	return nil, false, nil
}

type noNotice struct{}

func (noNotice) Current(context.Context, apix.Call) *rules.Notice { return nil }
