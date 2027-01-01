package edgestore

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type flagRig struct {
	t     *testing.T
	bench docstoretest.Bench
	store *outage
	clock *manual
	flags *Flags
}

func newFlagRig(t *testing.T, redis *redisx.Client, versionKey string) *flagRig {
	t.Helper()
	bench := docstoretest.Open(t)
	// The emulator's first answer can take longer than the snapshot's 3 s read bound. Ask it
	// once with the test's own deadline, so each test measures the snapshot and not the
	// emulator starting. The document asked for is never written.
	warm, err := docstore.Doc(flagsMeta, "never-written")
	if err != nil {
		t.Fatal(err)
	}
	var none map[string]any
	if found, err := bench.Store.ReadGlobal(t.Context(), warm, &none); err != nil || found {
		t.Fatalf("emulator warm-up read: found=%v err=%v", found, err)
	}
	r := &flagRig{
		t: t, bench: bench, store: &outage{FlagDocs: bench.Store},
		clock: &manual{now: time.Date(2026, 12, 10, 22, 0, 0, 0, time.UTC)},
	}
	r.flags = NewFlags(FlagsConfig{Docs: r.store, Redis: redis, VersionKey: versionKey}, r.clock, quiet())
	return r
}

func (r *flagRig) setVersion(version int64) {
	r.t.Helper()
	if _, err := r.bench.Raw.Collection(flagsMeta).Doc(flagsMetaState).Set(r.t.Context(), map[string]any{"version": version}); err != nil {
		r.t.Fatal(err)
	}
}

func (r *flagRig) setRule(key string, fields map[string]any) {
	r.t.Helper()
	if _, err := r.bench.Raw.Collection(flagsCollection).Doc(key).Set(r.t.Context(), fields); err != nil {
		r.t.Fatal(err)
	}
}

func (r *flagRig) snapshot() rules.FlagSnapshot {
	r.t.Helper()
	return r.flags.Snapshot(r.t.Context(), apitest.CallForTest(r.t, "uid-test-1"))
}

func ruleNamed(snap rules.FlagSnapshot, key string) (rules.FlagRule, bool) {
	for _, rule := range snap.Rules {
		if rule.Key == key {
			return rule, true
		}
	}
	return rules.FlagRule{}, false
}

func TestSnapshotIsUnconfiguredWithoutAFlagStore(t *testing.T) {
	t.Parallel()
	flags := NewFlags(FlagsConfig{}, &manual{}, quiet())
	if snap := flags.Snapshot(t.Context(), apitest.CallForTest(t, "uid-test-1")); snap.Configured || snap.Loaded {
		t.Fatalf("snapshot = %+v; want unconfigured", snap)
	}
}

func TestAColdSnapshotLoadsTheVersionAndEveryRule(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	r.setVersion(3)
	r.setRule("on", map[string]any{"active": true, "rollout_percentage": 100, "surfaces": []string{"mobile"}, "variant": "v"})
	r.setRule("half", map[string]any{"active": true, "rollout_percentage": 12.5, "allow_uids": []string{"uid-test-1"}, "surfaces": []string{"macos"}})
	r.setRule("bad-platforms", map[string]any{"active": true, "rollout_percentage": 100, "platforms": "ios", "surfaces": []string{"mobile"}})
	snap := r.snapshot()
	if !snap.Configured || !snap.Loaded || snap.Version != 3 || len(snap.Rules) != 3 || snap.Age != 0 {
		t.Fatalf("snapshot = %+v; want version 3 with 3 rules, just confirmed", snap)
	}
	on, _ := ruleNamed(snap, "on")
	if !on.Active || on.Rollout != 100 || on.Variant != "v" || len(on.Surfaces) != 1 {
		t.Errorf("rule on = %+v", on)
	}
	half, _ := ruleNamed(snap, "half")
	if half.Rollout != 12.5 || len(half.AllowUIDs) != 1 || half.AllowUIDs[0] != "uid-test-1" {
		t.Errorf("rule half = %+v", half)
	}
	// A rule whose platforms cannot be evaluated is served disabled on its surfaces.
	bad, found := ruleNamed(snap, "bad-platforms")
	if !found || bad.Active || len(bad.Surfaces) != 1 {
		t.Errorf("rule bad-platforms = %+v (found=%v); want it listed and inactive", bad, found)
	}
}

func TestAStoreWithNoStateDocumentIsVersionZero(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	if snap := r.snapshot(); !snap.Loaded || snap.Version != 0 || len(snap.Rules) != 0 {
		t.Fatalf("snapshot = %+v; want loaded at version 0 with no rules, as Python reads an empty store", snap)
	}
}

func TestTheSnapshotIsServedFromMemoryUntilACheckIsDue(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	r.setVersion(1)
	r.setRule("a", map[string]any{"active": true})
	r.snapshot()
	reads := r.store.reads.Load()
	r.setVersion(2)
	r.clock.advance(59 * time.Second)
	snap := r.snapshot()
	if snap.Version != 1 || r.store.reads.Load() != reads || snap.Age != 59*time.Second {
		t.Fatalf("snapshot = v%d age %v after %d more reads; want v1 from memory, 59 s old", snap.Version, snap.Age, r.store.reads.Load()-reads)
	}
}

func TestTheStorePollReloadsTheRulesOnlyWhenTheVersionChanged(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	r.setVersion(1)
	r.setRule("a", map[string]any{"active": true})
	r.snapshot()

	// A rule edited without a version bump is not seen: the version is the change signal.
	r.setRule("a", map[string]any{"active": false})
	r.clock.advance(60 * time.Second)
	reads := r.store.reads.Load()
	snap := r.snapshot()
	if a, _ := ruleNamed(snap, "a"); !a.Active || snap.Age != 0 || r.store.reads.Load()-reads != 1 {
		t.Fatalf("unchanged version: rule a = %+v, age %v, %d reads; want the held rules confirmed by one read", a, snap.Age, r.store.reads.Load()-reads)
	}

	r.setVersion(2)
	r.clock.advance(60 * time.Second)
	snap = r.snapshot()
	if a, _ := ruleNamed(snap, "a"); snap.Version != 2 || a.Active {
		t.Fatalf("changed version: snapshot v%d, rule a = %+v; want v2 with the edited rule", snap.Version, a)
	}
}

func TestAnUnreadableStoreKeepsTheHeldSnapshotAndItsAgeGrows(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	r.setVersion(5)
	r.setRule("a", map[string]any{"active": true})
	r.snapshot()
	r.store.down.Store(true)
	r.clock.advance(60 * time.Second)
	if snap := r.snapshot(); !snap.RefreshFailed || !snap.Loaded || snap.Age != time.Minute {
		t.Fatal("failed refresh lost snapshot or failure state")
	}
	for range 10 {
		r.clock.advance(60 * time.Second)
		r.snapshot()
	}
	snap := r.snapshot()
	if !snap.Loaded || snap.Version != 5 || snap.Age != 11*time.Minute {
		t.Fatalf("snapshot = v%d loaded=%v age %v; want v5 held, 11 min unconfirmed", snap.Version, snap.Loaded, snap.Age)
	}
	// The age is what lets the unit refuse it (departure E1).
	if rules.ServeSnapshot(snap.Configured, snap.Loaded, snap.Age, 10*time.Minute) != rules.SnapshotStale {
		t.Fatal("an 11 minute old snapshot must be stale against a 10 minute bound")
	}
	r.store.down.Store(false)
	r.clock.advance(60 * time.Second)
	if snap = r.snapshot(); snap.RefreshFailed || snap.Age != 0 || snap.Version != 5 {
		t.Fatalf("after the store returns: v%d age %v; want confirmed again", snap.Version, snap.Age)
	}
}

func TestAColdProcessWithAnUnreadableStoreIsNotLoadedAndTriesAgainOnTheNextCadence(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	var logs bytes.Buffer
	r.flags.log = slog.New(slog.NewTextHandler(&logs, nil))
	r.setVersion(1)
	r.store.down.Store(true)
	if snap := r.flags.WorkerSnapshot(t.Context()); !snap.Configured || snap.Loaded {
		t.Fatalf("snapshot = %+v; want configured and not loaded", snap)
	}
	if bytes.Contains(logs.Bytes(), []byte("loaded=true")) {
		t.Fatal("failed cold read reported a loaded snapshot")
	}
	r.store.down.Store(false)
	if snap := r.flags.WorkerSnapshot(t.Context()); snap.Loaded {
		t.Fatal("the store was asked again before a cadence elapsed")
	}
	r.clock.advance(60 * time.Second)
	if snap := r.flags.WorkerSnapshot(t.Context()); !snap.Loaded || snap.Version != 1 {
		t.Fatalf("snapshot = %+v; want loaded at version 1 after the poll", snap)
	}
	if bytes.Count(logs.Bytes(), []byte(`msg="flag snapshot loaded" loaded=true`)) != 1 {
		t.Fatalf("want one first-load log on recovery, got %s", &logs)
	}
	logs.Reset()
	r.setVersion(2)
	r.clock.advance(60 * time.Second)
	if snap := r.flags.WorkerSnapshot(t.Context()); snap.Version != 2 || logs.Len() != 0 {
		t.Fatalf("want silent reload to version 2, got version %d and logs %s", snap.Version, &logs)
	}
}

func TestRefreshCauseDistinguishesAccessFromDeadline(t *testing.T) {
	for err, want := range map[error]string{
		&docstore.CallError{Kind: docstore.KindRejected, Code: "PermissionDenied"}: "permission_denied",
		context.DeadlineExceeded:            "deadline_exceeded",
		rules.ErrUnreadableRule:             "unreadable_rule",
		errors.New("private server detail"): "store_unavailable",
	} {
		if got := refreshCause(err); got != want {
			t.Errorf("refreshCause(%T) = %q, want %q", err, got, want)
		}
	}
}

func TestARuleThatCannotBeReadFailsTheRefreshAndKeepsTheHeldSnapshot(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	r.setVersion(1)
	r.setRule("a", map[string]any{"active": true})
	r.snapshot()
	r.setRule("broken", map[string]any{"rollout_percentage": "half"})
	r.setVersion(2)
	r.clock.advance(60 * time.Second)
	snap := r.snapshot()
	if _, found := ruleNamed(snap, "broken"); found || snap.Version != 1 || snap.Age != 60*time.Second {
		t.Fatalf("snapshot = v%d age %v with %d rules; want v1 held and unconfirmed", snap.Version, snap.Age, len(snap.Rules))
	}
}

func TestTheRedisHintReloadsBeforeTheStorePollIsDue(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "omi_flags:version:")
	r := newFlagRig(t, client, key)
	r.setVersion(1)
	r.snapshot()
	r.setVersion(2)
	r.setRule("new", map[string]any{"active": true})

	// With no hint published, the change waits for the 60 s poll.
	r.clock.advance(15 * time.Second)
	if snap := r.snapshot(); snap.Version != 1 {
		t.Fatalf("no hint: snapshot v%d, want v1 until the poll", snap.Version)
	}
	// The writer publishes the version; the next 15 s check sees it differs and reloads.
	if err := client.SetEX(t.Context(), key, "2", time.Minute); err != nil {
		t.Fatal(err)
	}
	r.clock.advance(15 * time.Second)
	snap := r.snapshot()
	if _, found := ruleNamed(snap, "new"); snap.Version != 2 || !found {
		t.Fatalf("hinted: snapshot v%d (new rule found=%v); want v2 thirty seconds after the write", snap.Version, found)
	}
	// A hint equal to the held version reads nothing.
	reads := r.store.reads.Load()
	r.clock.advance(15 * time.Second)
	if r.snapshot(); r.store.reads.Load() != reads {
		t.Fatalf("a hint equal to the held version cost %d store reads", r.store.reads.Load()-reads)
	}
}

func TestConcurrentRequestsOnAColdProcessLoadTheStoreOnce(t *testing.T) {
	t.Parallel()
	r := newFlagRig(t, nil, "")
	r.setVersion(4)
	r.setRule("a", map[string]any{"active": true})
	call := apitest.CallForTest(t, "uid-test-1")
	versions := make([]int64, 8)
	var wg sync.WaitGroup
	for i := range versions {
		wg.Go(func() { versions[i] = r.flags.Snapshot(t.Context(), call).Version })
	}
	wg.Wait()
	for i, version := range versions {
		if version != 4 {
			t.Errorf("request %d saw version %d; a cold request waits for the first load", i, version)
		}
	}
	// One load is two scans: the version, then the rules.
	if got := r.store.reads.Load(); got != 2 {
		t.Fatalf("%d store scans for 8 concurrent cold requests, want 2", got)
	}
}
