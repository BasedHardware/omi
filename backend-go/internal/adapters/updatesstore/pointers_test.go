package updatesstore_test

import (
	"context"
	"encoding/json"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

const betaPath = "desktop_update_pointer:macos:beta"

func pointerFor(m rules.Manifest, generation int64) rules.PointerRelease {
	return rules.PointerRelease{
		Pointer: rules.Pointer{
			Platform: rules.MacOS, Channel: rules.Beta, ReleaseID: m.ReleaseID(), Version: m.Version(),
			BuildNumber: m.BuildNumber(), Generation: generation, UpdatedAt: now.Add(-time.Hour),
		},
		Manifest: m,
	}
}

func TestAPointerCachedByPythonIsServed(t *testing.T) {
	b := newBench(t)
	// json.dumps(default=str) of Python's cache value: updated_at is str(datetime).
	b.seed(betaPath, fixture(t, "python_pointer_cache.json"))
	b.seed(betaPath+":lkg", fixture(t, "python_pointer_cache.json"))
	got, ok := b.pointers.Live(context.Background(), live{}, rules.MacOS, rules.Beta)
	if !ok {
		t.Fatal("a pointer cached by Python was not served")
	}
	want := manifest(t, nil)
	if !got.Manifest.Equal(want) || got.Pointer.ReleaseID != "v0.11.300+11300-macos" || got.Pointer.Generation != 7 ||
		got.Pointer.Version != "0.11.300" || got.Pointer.BuildNumber != 11300 ||
		!got.Pointer.UpdatedAt.Equal(time.Date(2026, 12, 9, 18, 30, 0, 123456000, time.UTC)) {
		t.Errorf("pointer = %+v", got.Pointer)
	}
	_, age, known, ok := b.pointers.LastGood(context.Background(), live{}, rules.MacOS, rules.Beta)
	if !ok || !known || age != 13*time.Hour {
		t.Errorf("last good: ok %v, age %v known %v; want 13h", ok, age, known)
	}
}

func TestRememberWritesBothCopiesInTheShapePythonReads(t *testing.T) {
	b := newBench(t)
	release := pointerFor(manifest(t, nil), 8)
	serving := map[string]any{"python": "backend-00042-abc"}
	if err := b.pointers.Remember(context.Background(), live{}, release, serving); err != nil {
		t.Fatal(err)
	}
	b.wantTTL(betaPath, 300*time.Second)
	b.wantTTL(betaPath+":lkg", 30*24*time.Hour)
	payload, _ := b.value(betaPath)
	if lastGood, _ := b.value(betaPath + ":lkg"); lastGood != payload {
		t.Errorf("the two copies differ:\n%s\n%s", payload, lastGood)
	}
	var cached struct {
		Pointer  map[string]any `json:"pointer"`
		Manifest map[string]any `json:"manifest"`
		CachedAt string         `json:"cached_at"`
	}
	if err := json.Unmarshal([]byte(payload), &cached); err != nil {
		t.Fatal(err)
	}
	// What Python's _validate_cached_release reads.
	if cached.Pointer["platform"] != "macos" || cached.Pointer["channel"] != "beta" ||
		cached.Pointer["release_id"] != cached.Manifest["release_id"] || cached.Pointer["generation"] != float64(8) {
		t.Errorf("pointer = %v", cached.Pointer)
	}
	// datetime.fromisoformat reads these on every Python version in use.
	iso := regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00$`)
	updated, isText := cached.Pointer["updated_at"].(string)
	if !isText || !iso.MatchString(updated) || !iso.MatchString(cached.CachedAt) || cached.CachedAt != "2026-12-10T21:00:00.000000+00:00" {
		t.Errorf("updated_at %q, cached_at %q", updated, cached.CachedAt)
	}
	if backends, isMap := cached.Pointer["serving_backends"].(map[string]any); !isMap || backends["python"] != "backend-00042-abc" {
		t.Errorf("serving_backends = %v", cached.Pointer["serving_backends"])
	}
	// The manifest round-trips to the same contract value.
	got, ok := b.pointers.Live(context.Background(), live{}, rules.MacOS, rules.Beta)
	if !ok || !got.Manifest.Equal(release.Manifest) || got.Pointer.Generation != 8 || !got.Pointer.UpdatedAt.Equal(release.Pointer.UpdatedAt) {
		t.Errorf("read back ok %v pointer %+v", ok, got.Pointer)
	}
	if got.Manifest.Canonical(true) != release.Manifest.Canonical(true) {
		t.Error("the cached manifest is not canonically the one remembered")
	}
}

func TestRememberReplacesTheLastGoodCopyOfTheReleaseTheChannelLeft(t *testing.T) {
	b := newBench(t)
	old := manifest(t, func(raw map[string]any) {
		for _, key := range []string{"zip_url", "dmg_url"} {
			raw[key] = strings.ReplaceAll(textAt(t, raw, key), "v0.11.300+11300-macos", "v0.11.299+11299-macos")
		}
		contract := contractOf(t, raw)
		contract["app_release_id"], contract["app_version"], contract["app_build_number"] = "v0.11.299+11299-macos", "0.11.299", json.Number("11299")
		raw["release_id"], raw["version"], raw["build_number"] = "v0.11.299+11299-macos", "0.11.299", json.Number("11299")
	})
	if err := b.pointers.Remember(context.Background(), live{}, pointerFor(manifest(t, nil), 8), nil); err != nil {
		t.Fatal(err)
	}
	// The channel is rolled back to the older release: generation moves forward.
	if err := b.pointers.Remember(context.Background(), live{}, pointerFor(old, 9), nil); err != nil {
		t.Fatal(err)
	}
	lastGood, _, _, ok := b.pointers.LastGood(context.Background(), live{}, rules.MacOS, rules.Beta)
	if !ok || lastGood.Pointer.ReleaseID != "v0.11.299+11299-macos" || lastGood.Pointer.Generation != 9 {
		t.Errorf("last good after the move = %+v (ok %v); it must name the release the channel moved to", lastGood.Pointer, ok)
	}
	current, ok := b.pointers.Live(context.Background(), live{}, rules.MacOS, rules.Beta)
	if !ok || current.Pointer.ReleaseID != "v0.11.299+11299-macos" {
		t.Errorf("live after the move = %+v (ok %v)", current.Pointer, ok)
	}
}

func TestACachedPointerThatFailsValidationIsNotServedAndIsCounted(t *testing.T) {
	good := fixture(t, "python_pointer_cache.json")
	cases := map[string]string{
		"another channel":          strings.Replace(good, `"channel": "beta"`, `"channel": "stable"`, 1),
		"another platform":         strings.Replace(good, `"platform": "macos", "channel"`, `"platform": "windows", "channel"`, 1),
		"names another manifest":   strings.Replace(good, `"release_id": "v0.11.300+11300-macos", "version"`, `"release_id": "v0.11.299+11299-macos", "version"`, 1),
		"manifest breaks contract": strings.Replace(good, `"schema_version": 1, "version"`, `"schema_version": 2, "version"`, 1),
		"negative generation":      strings.Replace(good, `"generation": 7`, `"generation": -1`, 1),
		"no manifest":              `{"pointer": {"platform": "macos", "channel": "beta", "release_id": "v0.11.300+11300-macos"}}`,
		"not an object":            `[]`,
		"not json":                 `{`,
	}
	for name, payload := range cases {
		if payload == good {
			t.Fatalf("%s: the fixture was not changed", name)
		}
		b := newBench(t)
		b.seed(betaPath, payload)
		b.seed(betaPath+":lkg", payload)
		if got, ok := b.pointers.Live(context.Background(), live{}, rules.MacOS, rules.Beta); ok {
			t.Errorf("%s: served %+v", name, got.Pointer)
		}
		if _, _, _, ok := b.pointers.LastGood(context.Background(), live{}, rules.MacOS, rules.Beta); ok {
			t.Errorf("%s: served as last good", name)
		}
		if b.events.count(updatesstore.EventCacheCorrupt) != 2 {
			t.Errorf("%s: cache_corrupt counted %d times, want 2", name, b.events.count(updatesstore.EventCacheCorrupt))
		}
	}
}

func TestAMissingPointerIsAMissAndALastGoodCopyWithoutATimeHasUnknownAge(t *testing.T) {
	b := newBench(t)
	if _, ok := b.pointers.Live(context.Background(), live{}, rules.MacOS, rules.Stable); ok {
		t.Error("an absent pointer was served")
	}
	if b.events.count(updatesstore.EventCacheCorrupt) != 0 {
		t.Error("a miss was counted as corrupt")
	}
	withoutTime := strings.Replace(fixture(t, "python_pointer_cache.json"), `, "cached_at": "2026-12-10T08:00:00+00:00"`, ``, 1)
	b.seed(betaPath+":lkg", withoutTime)
	_, _, known, ok := b.pointers.LastGood(context.Background(), live{}, rules.MacOS, rules.Beta)
	if !ok || known {
		t.Errorf("last good without cached_at: ok %v, age known %v", ok, known)
	}
	// A request that ended reads and writes nothing.
	if _, ok := b.pointers.Live(context.Background(), live{err: errEnded}, rules.MacOS, rules.Beta); ok {
		t.Error("served for a request that ended")
	}
	if err := b.pointers.Remember(context.Background(), live{err: errEnded}, pointerFor(manifest(t, nil), 1), nil); err == nil {
		t.Error("Remember wrote for a request that ended")
	}
	b.wantAbsent(betaPath)
}

func textAt(t *testing.T, raw map[string]any, key string) string {
	t.Helper()
	text, ok := raw[key].(string)
	if !ok {
		t.Fatalf("%s is not text", key)
	}
	return text
}

func contractOf(t *testing.T, raw map[string]any) map[string]any {
	t.Helper()
	const key = "compatibility_contract"
	object, ok := raw[key].(map[string]any)
	if !ok {
		t.Fatalf("%s is not an object", key)
	}
	return object
}
