package updatesstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func bytesReader(s string) *strings.Reader { return strings.NewReader(s) }

func TestTheKeysAreTheOnesPythonUses(t *testing.T) {
	// Python: "cache:" + base64.b64encode(path.encode()).decode(), with the paths
	// github_releases_omi, github_releases_desktop and desktop_update_pointer:<platform>:<channel>.
	if got := updatesstore.FeedKeyForTest(updates.FeedFirmware); got != "cache:Z2l0aHViX3JlbGVhc2VzX29taQ==" {
		t.Errorf("firmware feed key = %q", got)
	}
	if got := updatesstore.FeedKeyForTest(updates.FeedDesktop); got != "cache:Z2l0aHViX3JlbGVhc2VzX2Rlc2t0b3A=" {
		t.Errorf("desktop feed key = %q", got)
	}
	if got := updatesstore.PointerKeyForTest(rules.MacOS, rules.Beta); got != "cache:ZGVza3RvcF91cGRhdGVfcG9pbnRlcjptYWNvczpiZXRh" {
		t.Errorf("macos beta pointer key = %q", got)
	}
	if got := updatesstore.PointerKeyForTest(rules.Windows, rules.Stable); got != "cache:ZGVza3RvcF91cGRhdGVfcG9pbnRlcjp3aW5kb3dzOnN0YWJsZQ==" {
		t.Errorf("windows stable pointer key = %q", got)
	}
}

func TestACachedListIsServedWithoutAskingGitHub(t *testing.T) {
	b := newBench(t)
	// As Python's set_generic_cache writes it: json.dumps of the raw GitHub releases.
	b.seed("github_releases_omi", `[{"tag_name": "Omi_CV1_v3.0.21", "draft": false, "prerelease": false, `+
		`"published_at": "2026-12-01T10:00:00Z", "body": "notes", "assets": [{"name": "ota.zip", `+
		`"browser_download_url": "https://example.test/ota.zip", "size": 5}], "author": null}]`)
	loaded, err := b.load(updates.FeedFirmware)
	if err != nil || loaded.Source != rules.ListFresh || !sameTags(loaded.Releases, "Omi_CV1_v3.0.21") {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	got := loaded.Releases[0]
	if got.Body != "notes" || got.PublishedAt != "2026-12-01T10:00:00Z" || len(got.Assets) != 1 ||
		got.Assets[0] != (rules.Asset{Name: "ota.zip", URL: "https://example.test/ota.zip"}) {
		t.Errorf("release = %+v", got)
	}
	if b.github.asks() != 0 {
		t.Errorf("GitHub was asked %d times on a cache hit", b.github.asks())
	}
}

func TestAMissRefreshesFromGitHubAndRecordsTheListAsLiveAndLastGood(t *testing.T) {
	b := newBench(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("v0.11.300+11300-macos")}}
	loaded, err := b.load(updates.FeedDesktop)
	if err != nil || loaded.Source != rules.ListFresh || !sameTags(loaded.Releases, "v0.11.300+11300-macos") {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	// The desktop feed keeps desktop tags and not firmware tags.
	if len(b.github.kept) != 2 || b.github.kept[0] || !b.github.kept[1] {
		t.Errorf("desktop feed kept (firmware, desktop) = %v", b.github.kept)
	}
	want := "[" + string(release("v0.11.300+11300-macos")) + "]"
	for _, path := range []string{"github_releases_desktop", "github_releases_desktop:lkg"} {
		if got, _ := b.value(path); got != want {
			t.Errorf("%s = %s, want the releases exactly as GitHub sent them", path, got)
		}
	}
	b.wantTTL("github_releases_desktop", 300*time.Second)
	b.wantTTL("github_releases_desktop:lkg", 24*time.Hour)
	b.wantTTL("github_releases_desktop:lkg:at", 24*time.Hour)
	if got, _ := b.value("github_releases_desktop:lkg:at"); got != `"2026-12-10T21:00:00Z"` {
		t.Errorf("last good time = %s", got)
	}
	// The second load is a hit.
	if _, err := b.load(updates.FeedDesktop); err != nil || b.github.asks() != 1 {
		t.Errorf("second load: err %v, GitHub asked %d times", err, b.github.asks())
	}
}

func TestTheFirmwareFeedKeepsFirmwareTags(t *testing.T) {
	b := newBench(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
	if _, err := b.load(updates.FeedFirmware); err != nil {
		t.Fatal(err)
	}
	if len(b.github.kept) != 2 || !b.github.kept[0] || b.github.kept[1] {
		t.Errorf("firmware feed kept (firmware, desktop) = %v", b.github.kept)
	}
	b.wantAbsent("github_releases_desktop")
}

func TestAFailedRefreshServesTheLastGoodListWithItsAgeAndNeverOverwritesIt(t *testing.T) {
	for _, outcome := range []rules.Fetch{rules.FetchFailed, rules.FetchEmpty} {
		b := newBench(t)
		lastGood := "[" + string(release("v0.11.299+11299-macos")) + "]"
		b.seed("github_releases_desktop:lkg", lastGood)
		b.seed("github_releases_desktop:lkg:at", `"2026-12-10T18:30:00Z"`)
		b.github.refresh = rules.Refresh{Outcome: outcome}
		if outcome == rules.FetchFailed {
			b.github.refresh.Cause = rules.CauseRateLimited
		}
		loaded, err := b.load(updates.FeedDesktop)
		if err != nil || loaded.Source != rules.ListLastGood || !sameTags(loaded.Releases, "v0.11.299+11299-macos") {
			t.Fatalf("outcome %d: Load = %+v, %v", outcome, loaded, err)
		}
		if !loaded.AgeKnown || loaded.LastGoodAge != 150*time.Minute || loaded.Cause != b.github.refresh.Cause {
			t.Errorf("outcome %d: age %v known %v cause %q", outcome, loaded.LastGoodAge, loaded.AgeKnown, loaded.Cause)
		}
		if got, _ := b.value("github_releases_desktop:lkg"); got != lastGood {
			t.Errorf("outcome %d: last good list was rewritten to %s", outcome, got)
		}
		if got := b.ttl("github_releases_desktop:lkg"); got > 600*time.Second {
			t.Errorf("outcome %d: last good lifetime was extended to %v by a refresh that produced nothing", outcome, got)
		}
		// Briefly cached under the live key so GitHub is not asked on every request.
		b.wantTTL("github_releases_desktop", 60*time.Second)
		if b.events.count(updatesstore.EventLastGoodServed) != 1 {
			t.Errorf("outcome %d: lkg_served counted %d times", outcome, b.events.count(updatesstore.EventLastGoodServed))
		}
	}
}

func TestALastGoodListWithoutARecordedTimeIsServedWithUnknownAge(t *testing.T) {
	b := newBench(t)
	// As Python leaves it: a last good list and no sibling time key.
	b.seed("github_releases_omi:lkg", "["+string(release("Omi_CV1_v3.0.21"))+"]")
	b.github.refresh = rules.Refresh{Outcome: rules.FetchFailed, Cause: rules.CauseTransport}
	loaded, err := b.load(updates.FeedFirmware)
	if err != nil || loaded.Source != rules.ListLastGood || loaded.AgeKnown {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	if b.events.count(updatesstore.EventLastGoodAgeUnknown) != 1 {
		t.Errorf("lkg_age_unknown counted %d times", b.events.count(updatesstore.EventLastGoodAgeUnknown))
	}
}

func TestAFailedRefreshWithNoLastGoodListServesWhatItReadForAMinuteAsPython(t *testing.T) {
	// U1, as utils/github_releases.py: with no usable last good list, the pages read before the
	// failure (possibly none) are written to the shared live key for 60 s and served; they are
	// never recorded as last good.
	for _, read := range [][]json.RawMessage{nil, {release("Omi_CV1_v3.0.21")}} {
		for _, lastGood := range []string{"", "[]", `{"message":"rate limited"}`} {
			b := newBench(t)
			if lastGood != "" {
				b.seed("github_releases_omi:lkg", lastGood)
			}
			b.github.refresh = rules.Refresh{Outcome: rules.FetchFailed, Raw: read, Cause: rules.CauseStatus}
			loaded, err := b.load(updates.FeedFirmware)
			want := rules.ListPartial
			if len(read) == 0 {
				want = rules.ListEmpty
			}
			if err != nil || loaded.Source != want || len(loaded.Releases) != len(read) || loaded.Cause != rules.CauseStatus {
				t.Fatalf("read %d, last good %q: Load = %+v, %v; want %d releases from %d", len(read), lastGood, loaded, err, len(read), want)
			}
			b.wantTTL("github_releases_omi", 60*time.Second)
			if lastGood == "" {
				b.wantAbsent("github_releases_omi:lkg")
			}
			b.wantAbsent("github_releases_omi:lkg:at")
			if b.events.count(updatesstore.EventPartialServed) != 1 {
				t.Errorf("read %d, last good %q: partial_served counted %d times", len(read), lastGood, b.events.count(updatesstore.EventPartialServed))
			}
			// The cached answer is served for the minute; GitHub is not asked again.
			if again, err := b.load(updates.FeedFirmware); err != nil || len(again.Releases) != len(read) || b.github.asks() != 1 {
				t.Errorf("read %d, last good %q: second load %+v, %v after %d asks", len(read), lastGood, again, err, b.github.asks())
			}
		}
	}
}

func TestARefreshCutShortBecauseTheRequestEndedServesAndWritesNothing(t *testing.T) {
	b := newBench(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchFailed, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}, Cause: rules.CauseCancelled}
	if _, err := b.load(updates.FeedFirmware); !errors.Is(err, context.Canceled) {
		t.Fatalf("err = %v, want context.Canceled", err)
	}
	b.wantAbsent("github_releases_omi")
}

func TestAnEmptyRefreshWithNoLastGoodListIsAnAnswerCachedForAMinute(t *testing.T) {
	b := newBench(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchEmpty}
	loaded, err := b.load(updates.FeedFirmware)
	if err != nil || loaded.Source != rules.ListEmpty || len(loaded.Releases) != 0 {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	if got, _ := b.value("github_releases_omi"); got != "[]" {
		t.Errorf("live key = %s, want []", got)
	}
	b.wantTTL("github_releases_omi", 60*time.Second)
	b.wantAbsent("github_releases_omi:lkg")
	b.wantAbsent("github_releases_omi:lkg:at")
	// The cached empty answer is still an empty answer, and GitHub is not asked again.
	loaded, err = b.load(updates.FeedFirmware)
	if err != nil || loaded.Source != rules.ListEmpty || b.github.asks() != 1 {
		t.Errorf("second Load = %+v, %v after %d asks", loaded, err, b.github.asks())
	}
}

func TestACappedRefreshIsServedRecordedAndCounted(t *testing.T) {
	b := newBench(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchCapped, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
	loaded, err := b.load(updates.FeedFirmware)
	if err != nil || loaded.Source != rules.ListFresh || !sameTags(loaded.Releases, "Omi_CV1_v3.0.21") {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	if b.events.count(updatesstore.EventCapped) != 1 {
		t.Errorf("release_list_capped counted %d times", b.events.count(updatesstore.EventCapped))
	}
	b.wantTTL("github_releases_omi:lkg", 24*time.Hour)
}

func TestACachedValueThatIsNotAListIsAMissAndIsCounted(t *testing.T) {
	for _, corrupt := range []string{`{"message":"API rate limit exceeded"}`, `null`, `not json`, `"text"`} {
		b := newBench(t)
		b.seed("github_releases_omi", corrupt)
		b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
		loaded, err := b.load(updates.FeedFirmware)
		if err != nil || !sameTags(loaded.Releases, "Omi_CV1_v3.0.21") || b.github.asks() != 1 {
			t.Fatalf("cached %q: Load = %+v, %v after %d asks", corrupt, loaded, err, b.github.asks())
		}
		if b.events.count(updatesstore.EventCacheCorrupt) != 1 {
			t.Errorf("cached %q: cache_corrupt counted %d times", corrupt, b.events.count(updatesstore.EventCacheCorrupt))
		}
	}
}

func TestACachedItemThatIsNotAReleaseIsLeftOutAndCounted(t *testing.T) {
	b := newBench(t)
	b.seed("github_releases_omi", `[`+string(release("Omi_CV1_v3.0.21"))+`, "text", {"tag_name": 7}, {"tag_name":"Omi_CV1_v3.0.20","assets":"none"}]`)
	loaded, err := b.load(updates.FeedFirmware)
	if err != nil || !sameTags(loaded.Releases, "Omi_CV1_v3.0.21") {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	if b.events.count(updatesstore.EventReleaseSkipped) != 3 {
		t.Errorf("release_skipped counted %d times, want 3", b.events.count(updatesstore.EventReleaseSkipped))
	}
}

func newBenchWithRedisDown(t *testing.T) *bench {
	t.Helper()
	// A port nothing listens on: every Redis call fails.
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 200 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := down.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	return newBenchOn(t, down)
}

func TestWithRedisDownTheListStillComesFromGitHubAndAFailedRefreshServesWhatItRead(t *testing.T) {
	b := newBenchWithRedisDown(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
	loaded, err := b.load(updates.FeedFirmware)
	if err != nil || loaded.Source != rules.ListFresh || !sameTags(loaded.Releases, "Omi_CV1_v3.0.21") {
		t.Fatalf("Load = %+v, %v", loaded, err)
	}
	if b.events.count(updatesstore.EventCacheReadFailed) != 1 || b.events.count(updatesstore.EventCacheWriteFailed) < 1 {
		t.Errorf("read failures %d, write failures %d", b.events.count(updatesstore.EventCacheReadFailed), b.events.count(updatesstore.EventCacheWriteFailed))
	}
	b.github.refresh = rules.Refresh{Outcome: rules.FetchFailed, Cause: rules.CauseBreakerOpen}
	if loaded, err := b.load(updates.FeedFirmware); err != nil || loaded.Source != rules.ListEmpty {
		t.Errorf("failed refresh with Redis down: %+v, %v; want Python's empty answer", loaded, err)
	}
}

func TestALoadForARequestThatEndedTouchesNothing(t *testing.T) {
	b := newBench(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
	if _, err := b.lists.Read(context.Background(), live{err: errEnded}, updates.FeedFirmware); !errors.Is(err, errEnded) {
		t.Fatalf("err = %v, want the request's error", err)
	}
	if b.github.asks() != 0 {
		t.Errorf("GitHub was asked %d times", b.github.asks())
	}
	b.wantAbsent("github_releases_omi")
}

func TestAReleaseReadByTagIsCachedWhetherOrNotGitHubHasIt(t *testing.T) {
	const tag, missing = "v0.12.600+12600-macos", "v0.12.601+12601-macos"
	b := newBench(t)
	b.github.byTag = map[string]json.RawMessage{tag: release(tag)}
	for range 3 {
		if got, ok := b.lists.ByTag(t.Context(), nil, tag); !ok || got.Tag != tag || len(got.Assets) != 1 {
			t.Errorf("ByTag = %+v, %t", got, ok)
		}
		if got, ok := b.lists.ByTag(t.Context(), nil, missing); ok {
			t.Errorf("a missing release was found: %+v", got)
		}
	}
	if b.github.asks() != 2 {
		t.Errorf("GitHub was asked %d times, want once per tag", b.github.asks())
	}
	b.wantTTL("github_release_by_tag:"+tag, time.Hour)
	b.wantTTL("github_release_by_tag:"+missing, time.Minute)

	ended, cancel := context.WithCancel(t.Context())
	cancel()
	b.lists.ByTag(ended, nil, "v0.12.602+12602-macos")
	b.wantAbsent("github_release_by_tag:v0.12.602+12602-macos")
}

// Keep the refresh open long enough for the second reader to see a cold live key.
type slowLister struct{ *lister }

func (l slowLister) List(ctx context.Context, active interface{ Err() error }, keep func(string) bool) rules.Refresh {
	refresh := l.lister.List(ctx, active, keep)
	<-clock.System{}.After(100 * time.Millisecond)
	return refresh
}

func TestConcurrentMissAsksGitHubOnce(t *testing.T) {
	b := newBench(t)
	const tag = "Omi_CV1_v3.0.21"
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release(tag)}}
	start := make(chan struct{})
	var readers sync.WaitGroup
	for range 2 {
		store, err := updatesstore.NewReleaseLists(b.redis, slowLister{b.github}, clock.System{}, b.namespace, nil)
		if err != nil {
			t.Fatal(err)
		}
		readers.Go(func() {
			<-start
			got, err := store.Read(t.Context(), live{}, updates.FeedFirmware)
			if err != nil || got.Source != rules.ListFresh || !sameTags(got.Releases, tag) {
				t.Errorf("Read = %+v, %v", got, err)
			}
		})
	}
	close(start)
	readers.Wait()
	b.wantAbsent("github_releases_omi:fill")
	if _, err := b.load(updates.FeedFirmware); err != nil || b.github.asks() != 1 {
		t.Fatalf("follow-up read: err %v, GitHub asked %d times", err, b.github.asks())
	}
}

type countingClock struct {
	clock.Fixed
	ticks int
}

func (c *countingClock) After(d time.Duration) <-chan time.Time {
	c.ticks++
	return c.Fixed.After(d)
}

type hookLive struct {
	calls int
	on    func(int) error
}

func (h *hookLive) Err() error {
	h.calls++
	return h.on(h.calls)
}

func TestFillWaiterServesLastGoodImmediatelyWithoutSleeping(t *testing.T) {
	b := newBench(t)
	b.seed("github_releases_desktop:fill", "other")
	b.seed("github_releases_desktop:lkg", "["+string(release("v0.11.299+11299-macos"))+"]")
	b.seed("github_releases_desktop:lkg:at", `"2026-12-10T18:30:00Z"`)
	clk := &countingClock{Fixed: fixed}
	lists, err := updatesstore.NewReleaseLists(b.redis, b.github, clk, b.namespace, func(_ updates.Feed, e updatesstore.Event) {
		b.events.add(e)
	})
	if err != nil {
		t.Fatal(err)
	}
	got, err := lists.Read(t.Context(), live{}, updates.FeedDesktop)
	if err != nil || got.Source != rules.ListLastGood || !sameTags(got.Releases, "v0.11.299+11299-macos") {
		t.Fatalf("Read = %+v, %v", got, err)
	}
	if clk.ticks != 0 {
		t.Fatalf("waiter slept %d ticks despite :lkg being present", clk.ticks)
	}
	if !got.AgeKnown || got.LastGoodAge != 150*time.Minute || b.events.count(updatesstore.EventLastGoodServed) != 1 || b.github.asks() != 0 {
		t.Fatalf("age %v known %t, events %d, GitHub asks %d", got.LastGoodAge, got.AgeKnown, b.events.count(updatesstore.EventLastGoodServed), b.github.asks())
	}
	b.wantAbsent("github_releases_desktop")
	if owner, _ := b.value("github_releases_desktop:fill"); owner != "other" {
		t.Fatalf("waiter changed claim to %q", owner)
	}
}

func TestFillWaiterRechecksLiveAndCancellationBeforeLastGood(t *testing.T) {
	t.Run("prefers fresh live published after miss", func(t *testing.T) {
		b := newBench(t)
		b.seed("github_releases_desktop:fill", "other")
		b.seed("github_releases_desktop:lkg", "["+string(release("v0.11.299+11299-macos"))+"]")
		clk := &countingClock{Fixed: fixed}
		lists, err := updatesstore.NewReleaseLists(b.redis, b.github, clk, b.namespace, func(_ updates.Feed, e updatesstore.Event) {
			b.events.add(e)
		})
		if err != nil {
			t.Fatal(err)
		}
		req := &hookLive{on: func(call int) error {
			if call == 2 {
				b.seed("github_releases_desktop", "["+string(release("v0.12.001+12001-macos"))+"]")
			}
			return nil
		}}
		got, err := lists.Read(t.Context(), req, updates.FeedDesktop)
		if err != nil || got.Source != rules.ListFresh || !sameTags(got.Releases, "v0.12.001+12001-macos") {
			t.Fatalf("Read = %+v, %v", got, err)
		}
		if clk.ticks != 0 || b.github.asks() != 0 || b.events.count(updatesstore.EventLastGoodServed) != 0 {
			t.Fatalf("ticks %d, asks %d, lkg events %d", clk.ticks, b.github.asks(), b.events.count(updatesstore.EventLastGoodServed))
		}
	})

	for _, cancelOnCall := range []int{2, 3, 4} {
		t.Run("returns cancellation instead of serving lkg", func(t *testing.T) {
			b := newBench(t)
			b.seed("github_releases_desktop:fill", "other")
			b.seed("github_releases_desktop:lkg", "["+string(release("v0.11.299+11299-macos"))+"]")
			clk := &countingClock{Fixed: fixed}
			lists, err := updatesstore.NewReleaseLists(b.redis, b.github, clk, b.namespace, func(_ updates.Feed, e updatesstore.Event) {
				b.events.add(e)
			})
			if err != nil {
				t.Fatal(err)
			}
			req := &hookLive{on: func(call int) error {
				if call >= cancelOnCall {
					return context.Canceled
				}
				return nil
			}}
			_, err = lists.Read(t.Context(), req, updates.FeedDesktop)
			if !errors.Is(err, context.Canceled) || clk.ticks != 0 || b.github.asks() != 0 || b.events.count(updatesstore.EventLastGoodServed) != 0 {
				t.Fatalf("cancelOnCall=%d: err=%v, ticks %d, asks %d, lkg events %d", cancelOnCall, err, clk.ticks, b.github.asks(), b.events.count(updatesstore.EventLastGoodServed))
			}
		})
	}
}

func TestFillWaiterWithoutLastGoodRefreshesOnce(t *testing.T) {
	b := newBench(t)
	b.seed("github_releases_omi:fill", "other")
	b.seed("github_releases_omi:lkg", "[]")
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
	got, err := b.load(updates.FeedFirmware)
	if err != nil || got.Source != rules.ListFresh || b.github.asks() != 1 {
		t.Fatalf("Read = %+v, %v after %d asks", got, err, b.github.asks())
	}
}

func TestFillClaimUnavailableStillAsksGitHubOnce(t *testing.T) {
	b := newBenchWithRedisDown(t)
	b.github.refresh = rules.Refresh{Outcome: rules.FetchComplete, Raw: []json.RawMessage{release("Omi_CV1_v3.0.21")}}
	for _, client := range []*redisx.Client{b.redis, nil} {
		lists, err := updatesstore.NewReleaseLists(client, b.github, fixed, b.namespace, nil)
		if err != nil {
			t.Fatal(err)
		}
		before := b.github.asks()
		got, err := lists.Read(t.Context(), live{}, updates.FeedFirmware)
		if err != nil || got.Source != rules.ListFresh || b.github.asks() != before+1 {
			t.Fatalf("Read = %+v, %v after %d asks", got, err, b.github.asks()-before)
		}
	}
}

type cancelOnTick struct {
	clock.Fixed
	cancel context.CancelFunc
}

func (c cancelOnTick) After(d time.Duration) <-chan time.Time {
	c.cancel()
	return c.Fixed.After(d)
}

func TestFillWaiterStopsWhenRequestEnds(t *testing.T) {
	b := newBench(t)
	b.seed("github_releases_omi:fill", "other")
	for _, endCall := range []bool{false, true} {
		ended, cancel := context.WithCancel(t.Context())
		ctx, call := ended, t.Context()
		if endCall {
			ctx, call = call, ctx
		}
		lists, err := updatesstore.NewReleaseLists(b.redis, b.github, cancelOnTick{fixed, cancel}, b.namespace, nil)
		if err != nil {
			cancel()
			t.Fatal(err)
		}
		_, err = lists.Read(ctx, call, updates.FeedFirmware)
		cancel()
		if !errors.Is(err, context.Canceled) || b.github.asks() != 0 {
			t.Fatalf("Read error %v, GitHub asked %d times", err, b.github.asks())
		}
	}
}
