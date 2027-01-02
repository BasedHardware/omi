package updatesstore

import (
	"cmp"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// feedPath is the cache path Python uses for a feed.
func feedPath(f updates.Feed) string {
	switch f {
	case updates.FeedFirmware:
		return "github_releases_omi"
	case updates.FeedDesktop:
		return "github_releases_desktop"
	}
	return "github_releases_unknown"
}

// feedKeeps is the tag filter of a feed.
func feedKeeps(f updates.Feed) func(tag string) bool {
	switch f {
	case updates.FeedFirmware:
		return rules.FirmwareTag
	case updates.FeedDesktop:
		return rules.DesktopTag
	}
	return func(string) bool { return false }
}

// Event is something worth counting about a load. The set is closed, so it is safe as a
// metric label.
type Event string

// The events.
const (
	// EventCacheReadFailed: Redis did not answer a read; the load went on as a miss.
	EventCacheReadFailed Event = "cache_read_failed"
	// EventCacheWriteFailed: Redis did not accept a write; the answer is unaffected.
	EventCacheWriteFailed Event = "cache_write_failed"
	// EventCacheCorrupt: a cached value was not a release list.
	EventCacheCorrupt Event = "cache_corrupt"
	// EventReleaseSkipped: a cached item was not shaped like a release and was left out.
	EventReleaseSkipped Event = "release_skipped"
	// EventLastGoodServed: the refresh did not produce a list and the last good one was served.
	EventLastGoodServed Event = "lkg_served"
	// EventLastGoodAgeUnknown: the served last good list has no recorded time.
	EventLastGoodAgeUnknown Event = "lkg_age_unknown"
	// EventCapped: the refresh stopped at the page cap; older releases were not read.
	EventCapped Event = "release_list_capped"
	// EventPartialServed: the refresh failed, no last good list exists, and what it collected
	// (possibly nothing) was served, as Python does.
	EventPartialServed Event = "partial_served"
)

// Lister refreshes a release list from GitHub. internal/adapters/githubreleases implements it.
type Lister interface {
	List(ctx context.Context, live interface{ Err() error }, keep func(tag string) bool) rules.Refresh
	ByTag(ctx context.Context, tag string) (release json.RawMessage, found bool)
}

// ReleaseLists serves release lists from the cache shared with Python, refreshing from
// GitHub on a miss. It is safe for concurrent use.
type ReleaseLists struct {
	cache   cache
	github  Lister
	clock   clock.Clock
	observe func(updates.Feed, Event)
}

// NewReleaseLists returns the store. observe is called for each Event; it may be nil.
// A nil Redis client disables caching. namespace must be empty outside tests.
func NewReleaseLists(redis *redisx.Client, github Lister, c clock.Clock, namespace string, observe func(updates.Feed, Event)) (*ReleaseLists, error) {
	if github == nil || c == nil {
		return nil, errors.New("updatesstore: a lister and a clock are required")
	}
	if observe == nil {
		observe = func(updates.Feed, Event) {}
	}
	return &ReleaseLists{cache: cache{redis: redis, namespace: namespace}, github: github, clock: c, observe: observe}, nil
}

// Loaded is a release list and where it came from.
type Loaded struct {
	Releases []rules.Release
	// Source is ListFresh (the live cache or a refresh), ListLastGood, ListEmpty or
	// ListPartial.
	Source rules.ListSource
	// LastGoodAge is how old a served last-known-good list is; AgeKnown is false when its
	// time was never recorded.
	LastGoodAge time.Duration
	AgeKnown    bool
	// Cause is why the refresh failed, when Source is ListLastGood or ListPartial.
	Cause rules.FetchCause
}

// Load implements updates.Releases.
func (s *ReleaseLists) Load(ctx context.Context, call apix.Call, feed updates.Feed) (updates.ReleaseList, error) {
	loaded, err := s.Read(ctx, call, feed)
	return updates.ReleaseList{Releases: loaded.Releases, Source: loaded.Source}, err
}

// How long one release looked up by tag is cached, found or not.
const (
	byTagTTL     = time.Hour
	byTagMissTTL = time.Minute
)

// ByTag implements updates.Releases. The answer is cached as a list of one release, or none.
func (s *ReleaseLists) ByTag(ctx context.Context, _ apix.Call, tag string) (rules.Release, bool) {
	const feed = updates.FeedDesktop
	path := "github_release_by_tag:" + tag
	raw, cached := s.read(ctx, feed, path)
	if !cached {
		ttl := byTagMissTTL
		if release, found := s.github.ByTag(ctx, tag); found {
			raw, ttl = []json.RawMessage{release}, byTagTTL
		} else if ctx.Err() != nil {
			return rules.Release{}, false // the request ended: not an answer worth caching
		}
		s.write(ctx, feed, path, raw, ttl)
	}
	releases := s.loaded(feed, raw, rules.ListFresh).Releases
	if len(releases) == 0 {
		return rules.Release{}, false
	}
	return releases[0], true
}

// Read returns the feed's releases and where they came from. A cached list is served as it
// is. On a miss the list is refreshed; only a complete refresh is recorded as good, and a
// failed one serves the last good list or, with none, what it collected (U1: Python's
// answer). A refresh cut short because the request ended returns the request's error.
//
// live is the request's apix.Call; only its Err is used.
func (s *ReleaseLists) Read(ctx context.Context, live interface{ Err() error }, feed updates.Feed) (Loaded, error) {
	if err := cmp.Or(live.Err(), ctx.Err()); err != nil {
		return Loaded{}, err
	}
	path := feedPath(feed)
	if raw, ok := s.read(ctx, feed, path); ok {
		return s.loaded(feed, raw, rules.ListFresh), nil
	}
	r := s.cache.redis
	if r == nil {
		return s.refresh(ctx, live, feed)
	}
	key, token := s.cache.key(path+":fill"), rand.Text()
	claimed, err := r.Claim(ctx, key, token, 30*time.Second)
	switch {
	case err != nil:
		s.observe(feed, EventCacheWriteFailed)
	case claimed:
		defer func() {
			const release = "if redis.call('GET',KEYS[1]) == ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0"
			if _, err := r.Do(context.WithoutCancel(ctx), "EVAL", release, "1", key, token); err != nil {
				s.observe(feed, EventCacheWriteFailed)
			}
		}()
		// A previous holder may have filled and released since our miss.
		if raw, _ := s.recheckLive(ctx, feed); raw != nil {
			return s.loaded(feed, raw, rules.ListFresh), nil
		}
	default:
		if loaded, ok := s.waitForFill(ctx, live, feed); ok {
			return loaded, nil
		}
	}
	return s.refresh(ctx, live, feed)
}

func (s *ReleaseLists) refresh(ctx context.Context, live interface{ Err() error }, feed updates.Feed) (Loaded, error) {
	if err := cmp.Or(live.Err(), ctx.Err()); err != nil {
		return Loaded{}, err
	}
	refresh := s.github.List(ctx, live, feedKeeps(feed))
	if refresh.Outcome == rules.FetchCapped {
		s.observe(feed, EventCapped)
	}
	lastGood, hasLastGood := []json.RawMessage(nil), false
	if refresh.Outcome == rules.FetchEmpty || refresh.Outcome == rules.FetchFailed {
		lastGood, hasLastGood = s.read(ctx, feed, feedPath(feed)+":lkg")
		hasLastGood = hasLastGood && len(lastGood) > 0
	}
	plan := rules.PlanReleaseList(refresh.Outcome, hasLastGood)
	switch plan.Serve {
	case rules.ListFresh:
		s.write(ctx, feed, feedPath(feed), refresh.Raw, plan.LiveTTL)
		if plan.StoreLastGood {
			s.recordLastGood(ctx, feed, refresh.Raw)
		}
		return s.loaded(feed, refresh.Raw, rules.ListFresh), nil
	case rules.ListLastGood:
		s.write(ctx, feed, feedPath(feed), lastGood, plan.LiveTTL)
		return s.serveLastGood(ctx, feed, lastGood, refresh.Cause), nil
	case rules.ListEmpty:
		s.write(ctx, feed, feedPath(feed), nil, plan.LiveTTL)
		return Loaded{Source: rules.ListEmpty}, nil
	case rules.ListPartial:
	}
	if refresh.Cause == rules.CauseCancelled {
		// Python's request is cancelled with its task and writes nothing; nobody reads this one.
		return Loaded{}, cmp.Or(live.Err(), ctx.Err(), context.Canceled)
	}
	s.write(ctx, feed, feedPath(feed), refresh.Raw, plan.LiveTTL)
	s.observe(feed, EventPartialServed)
	loaded := s.loaded(feed, refresh.Raw, rules.ListPartial)
	loaded.Cause = refresh.Cause
	return loaded, nil
}

// Rechecks count a read failure once and stop polling. The initial read already
// counted any corrupt value. An empty cached list is a hit, distinct from nil.
func (s *ReleaseLists) recheckLive(ctx context.Context, feed updates.Feed) (raw []json.RawMessage, failed bool) {
	payload, found, err := s.cache.get(ctx, feedPath(feed))
	if err != nil {
		s.observe(feed, EventCacheReadFailed)
		return nil, true
	}
	if !found {
		return nil, false
	}
	raw, _ = decodeList(payload)
	return raw, false
}

func (s *ReleaseLists) tryImmediateFill(ctx context.Context, live interface{ Err() error }, feed updates.Feed) (Loaded, bool) {
	if live.Err() != nil || ctx.Err() != nil {
		return Loaded{}, false
	}
	if raw, _ := s.recheckLive(ctx, feed); raw != nil {
		return s.loaded(feed, raw, rules.ListFresh), true
	}
	if live.Err() != nil || ctx.Err() != nil {
		return Loaded{}, false
	}
	if raw, ok := s.read(ctx, feed, feedPath(feed)+":lkg"); ok && len(raw) > 0 {
		if live.Err() != nil || ctx.Err() != nil {
			return Loaded{}, false
		}
		return s.serveLastGood(ctx, feed, raw, rules.CauseNone), true
	}
	return Loaded{}, false
}

// A waiter never publishes the last good list over the holder's in-flight refresh.
// Recheck cancellation and live cache first; if lastGood is present, serve it
// immediately instead of sleeping for the holder.
func (s *ReleaseLists) waitForFill(ctx context.Context, live interface{ Err() error }, feed updates.Feed) (Loaded, bool) {
	if loaded, ok := s.tryImmediateFill(ctx, live, feed); ok || live.Err() != nil || ctx.Err() != nil {
		return loaded, ok
	}
	const tick, budget = 50 * time.Millisecond, 2 * time.Second
	wait, cancel := context.WithTimeout(ctx, budget)
	defer cancel()
	for range budget / tick {
		select {
		case <-wait.Done():
		case <-s.clock.After(tick):
		}
		if live.Err() != nil || ctx.Err() != nil {
			return Loaded{}, false
		}
		if wait.Err() != nil {
			break
		}
		raw, failed := s.recheckLive(wait, feed)
		if failed {
			break
		}
		if raw != nil {
			return s.loaded(feed, raw, rules.ListFresh), true
		}
	}
	return Loaded{}, false
}

func (s *ReleaseLists) serveLastGood(ctx context.Context, feed updates.Feed, raw []json.RawMessage, cause rules.FetchCause) Loaded {
	s.observe(feed, EventLastGoodServed)
	loaded := s.loaded(feed, raw, rules.ListLastGood)
	loaded.Cause = cause
	loaded.LastGoodAge, loaded.AgeKnown = s.lastGoodAge(ctx, feed)
	return loaded
}

func (s *ReleaseLists) loaded(feed updates.Feed, raw []json.RawMessage, source rules.ListSource) Loaded {
	releases, skipped := decodeReleases(raw)
	for range skipped {
		s.observe(feed, EventReleaseSkipped)
	}
	if len(releases) == 0 && (source == rules.ListFresh || source == rules.ListPartial) {
		source = rules.ListEmpty
	}
	return Loaded{Releases: releases, Source: source}
}

// read returns a cached list. A Redis failure or a value that is not a list is a miss.
func (s *ReleaseLists) read(ctx context.Context, feed updates.Feed, path string) ([]json.RawMessage, bool) {
	payload, ok, err := s.cache.get(ctx, path)
	if err != nil {
		s.observe(feed, EventCacheReadFailed)
		return nil, false
	}
	if !ok {
		return nil, false
	}
	raw, ok := decodeList(payload)
	if !ok {
		s.observe(feed, EventCacheCorrupt)
	}
	return raw, ok
}

func (s *ReleaseLists) write(ctx context.Context, feed updates.Feed, path string, raw []json.RawMessage, ttl time.Duration) {
	payload, err := encodeList(raw)
	if err == nil {
		err = s.cache.set(ctx, path, payload, ttl)
	}
	if err != nil {
		s.observe(feed, EventCacheWriteFailed)
	}
}

// recordLastGood stores the list and the time it was fetched. The time lives in its own key
// because the list's value is shared with Python, which expects a bare list there.
func (s *ReleaseLists) recordLastGood(ctx context.Context, feed updates.Feed, raw []json.RawMessage) {
	s.write(ctx, feed, feedPath(feed)+":lkg", raw, rules.ReleaseListLastGoodTTL)
	stamp, err := json.Marshal(s.clock.Now().UTC().Format(time.RFC3339Nano))
	if err == nil {
		err = s.cache.set(ctx, feedPath(feed)+":lkg:at", string(stamp), rules.ReleaseListLastGoodTTL)
	}
	if err != nil {
		s.observe(feed, EventCacheWriteFailed)
	}
}

func (s *ReleaseLists) lastGoodAge(ctx context.Context, feed updates.Feed) (time.Duration, bool) {
	payload, ok, err := s.cache.get(ctx, feedPath(feed)+":lkg:at")
	var recorded string
	if err != nil || !ok || json.Unmarshal([]byte(payload), &recorded) != nil {
		s.observe(feed, EventLastGoodAgeUnknown)
		return 0, false
	}
	age, known := rules.LastGoodAge(recorded, s.clock.Now())
	if !known {
		s.observe(feed, EventLastGoodAgeUnknown)
	}
	return age, known
}

// wireRelease is a GitHub release as the rules read it.
type wireRelease struct {
	Tag         string      `json:"tag_name"`
	Draft       bool        `json:"draft"`
	Prerelease  bool        `json:"prerelease"`
	PublishedAt string      `json:"published_at"`
	Body        string      `json:"body"`
	Assets      []wireAsset `json:"assets"`
}

type wireAsset struct {
	Name string `json:"name"`
	URL  string `json:"browser_download_url"`
}

// decodeReleases turns raw releases into the values the rules read. An item that is not
// shaped like a release is left out and counted: it cannot be offered to anyone.
func decodeReleases(raw []json.RawMessage) (releases []rules.Release, skipped int) {
	for _, item := range raw {
		var wire wireRelease
		if err := json.Unmarshal(item, &wire); err != nil {
			skipped++
			continue
		}
		release := rules.Release{
			Tag: wire.Tag, Draft: wire.Draft, Prerelease: wire.Prerelease, PublishedAt: wire.PublishedAt, Body: wire.Body,
		}
		for _, asset := range wire.Assets {
			release.Assets = append(release.Assets, rules.Asset{Name: asset.Name, URL: asset.URL})
		}
		releases = append(releases, release)
	}
	return releases, skipped
}
