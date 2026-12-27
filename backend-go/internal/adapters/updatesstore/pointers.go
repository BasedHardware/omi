package updatesstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// pointerPath is the cache path of a channel pointer; its last-known-good copy is at
// pointerPath + ":lkg".
func pointerPath(platform rules.Platform, channel rules.Channel) string {
	return "desktop_update_pointer:" + string(platform) + ":" + string(channel)
}

// cachedPointer is a pointer release as both runtimes cache it.
type cachedPointer struct {
	Pointer  cachedPointerView `json:"pointer"`
	Manifest map[string]any    `json:"manifest"`
	CachedAt string            `json:"cached_at"`
}

type cachedPointerView struct {
	Platform    string `json:"platform"`
	Channel     string `json:"channel"`
	ReleaseID   string `json:"release_id"`
	Version     any    `json:"version"`
	BuildNumber any    `json:"build_number"`
	Generation  any    `json:"generation"`
	UpdatedAt   any    `json:"updated_at"`
	// Serving is kept as it was stored; this module does not interpret provenance.
	Serving any `json:"serving_backends,omitempty"`
}

// pyTime is the layout Go writes for an instant Python must read with fromisoformat.
const pyTime = "2006-01-02T15:04:05.000000-07:00"

// encodePointer renders a pointer release for the cache.
func encodePointer(release rules.PointerRelease, serving any, cachedAt time.Time) (string, error) {
	pointer := release.Pointer
	data, err := json.Marshal(cachedPointer{
		Pointer: cachedPointerView{
			Platform: string(pointer.Platform), Channel: string(pointer.Channel), ReleaseID: pointer.ReleaseID,
			Version: pointer.Version, BuildNumber: pointer.BuildNumber, Generation: pointer.Generation,
			UpdatedAt: pointer.UpdatedAt.UTC().Format(pyTime), Serving: serving,
		},
		Manifest: release.Manifest.Fields(),
		CachedAt: cachedAt.UTC().Format(pyTime),
	})
	return string(data), err
}

// parseCachedTime reads an instant as either runtime writes it: Python's str(datetime)
// ("2026-12-10 21:00:00.123456+00:00") or ISO 8601.
func parseCachedTime(value any) (time.Time, bool) {
	text, ok := value.(string)
	if !ok {
		return time.Time{}, false
	}
	text = strings.Replace(text, " ", "T", 1)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05.999999999"} {
		if at, err := time.Parse(layout, text); err == nil {
			return at.UTC(), true
		}
	}
	return time.Time{}, false
}

// decodePointer validates a cached pointer release before it is served: it must be for this
// platform and channel, its manifest must satisfy the contract, and the pointer must name
// that manifest. cachedAt is the zero time when the entry does not say when it was written.
func decodePointer(payload string, platform rules.Platform, channel rules.Channel) (release rules.PointerRelease, cachedAt time.Time, ok bool) {
	decoder := json.NewDecoder(bytes.NewReader([]byte(payload)))
	decoder.UseNumber()
	var cached cachedPointer
	if err := decoder.Decode(&cached); err != nil || cached.Manifest == nil {
		return rules.PointerRelease{}, time.Time{}, false
	}
	manifest, refusal := rules.ValidateManifest(cached.Manifest)
	if refusal != nil {
		return rules.PointerRelease{}, time.Time{}, false
	}
	view := cached.Pointer
	if !rules.CachedPointerValid(platform, channel, view.Platform, view.Channel, view.ReleaseID, manifest) {
		return rules.PointerRelease{}, time.Time{}, false
	}
	generation, valid := rules.Generation(view.Generation)
	if !valid {
		return rules.PointerRelease{}, time.Time{}, false
	}
	pointer := rules.Pointer{
		Platform: platform, Channel: channel, ReleaseID: view.ReleaseID, Version: manifest.Version(),
		BuildNumber: manifest.BuildNumber(), Generation: generation,
	}
	if at, known := parseCachedTime(view.UpdatedAt); known {
		pointer.UpdatedAt = at
	}
	cachedAt, _ = parseCachedTime(cached.CachedAt)
	return rules.PointerRelease{Pointer: pointer, Manifest: manifest}, cachedAt, true
}

// PointerCache is the Redis copy of the channel pointers, shared with Python key for key. It
// is a copy only: a pointer move is decided against Firestore, never against this cache.
type PointerCache struct {
	cache   cache
	clock   clock.Clock
	observe func(Event)
}

// NewPointerCache returns the cache. observe is called for each Event; it may be nil.
// namespace must be empty outside tests.
func NewPointerCache(redis *redisx.Client, c clock.Clock, namespace string, observe func(Event)) (*PointerCache, error) {
	if redis == nil || c == nil {
		return nil, errors.New("updatesstore: redis and a clock are required")
	}
	if observe == nil {
		observe = func(Event) {}
	}
	return &PointerCache{cache: cache{redis: redis, namespace: namespace}, clock: c, observe: observe}, nil
}

// Live returns the cached pointer release of a channel. ok is false on a miss, on a Redis
// failure, and for an entry that fails validation: each of those sends the caller to
// Firestore.
func (p *PointerCache) Live(ctx context.Context, live interface{ Err() error }, platform rules.Platform, channel rules.Channel) (rules.PointerRelease, bool) {
	release, _, ok, _ := p.read(ctx, live, pointerPath(platform, channel), platform, channel)
	return release, ok
}

// LastGood returns the last pointer release this channel served from Firestore, and how old
// that copy is. ageKnown is false when the entry does not say when it was written.
func (p *PointerCache) LastGood(ctx context.Context, live interface{ Err() error }, platform rules.Platform, channel rules.Channel) (release rules.PointerRelease, age time.Duration, ageKnown, ok bool) {
	release, cachedAt, ok, _ := p.read(ctx, live, pointerPath(platform, channel)+":lkg", platform, channel)
	if !ok || cachedAt.IsZero() {
		return release, 0, false, ok
	}
	return release, max(0, p.clock.Now().Sub(cachedAt)), true, true
}

func (p *PointerCache) read(ctx context.Context, live interface{ Err() error }, path string, platform rules.Platform, channel rules.Channel) (rules.PointerRelease, time.Time, bool, bool) {
	if live.Err() != nil {
		return rules.PointerRelease{}, time.Time{}, false, false
	}
	payload, found, err := p.cache.get(ctx, path)
	if err != nil {
		p.observe(EventCacheReadFailed)
		return rules.PointerRelease{}, time.Time{}, false, false
	}
	if !found {
		return rules.PointerRelease{}, time.Time{}, false, false
	}
	release, cachedAt, ok := decodePointer(payload, platform, channel)
	if !ok {
		var marker struct {
			Pending bool `json:"pending"`
		}
		if channel == rules.Beta && json.Unmarshal([]byte(payload), &marker) == nil && marker.Pending {
			return release, cachedAt, false, true
		}
		p.observe(EventCacheCorrupt)
	}
	return release, cachedAt, ok, false
}

// Remember records a pointer release just read from, or just committed to, Firestore as both
// the live and the last-known-good copy. After a pointer move this replaces the copy of the
// release the channel moved away from, so a later Firestore outage cannot bring it back.
func (p *PointerCache) Remember(ctx context.Context, live interface{ Err() error }, release rules.PointerRelease, serving any) error {
	_, err := p.publish(ctx, live, release, serving)
	return err
}

// publish returns the winning cached value when a newer generation prevented the write.
func (p *PointerCache) publish(ctx context.Context, live interface{ Err() error }, release rules.PointerRelease, serving any) (string, error) {
	if err := live.Err(); err != nil {
		return "", err
	}
	payload, err := encodePointer(release, serving, p.clock.Now())
	if err != nil {
		return "", err
	}
	path := pointerPath(release.Pointer.Platform, release.Pointer.Channel)
	result, err := p.cache.redis.Do(ctx, "EVAL", rememberPointer, "2", p.cache.key(path), p.cache.key(path+":lkg"),
		payload, redisx.Itoa(release.Pointer.Generation), redisx.Itoa(int64(rules.PointerLiveTTL/time.Second)),
		redisx.Itoa(int64(rules.PointerLastGoodTTL/time.Second)))
	if err != nil {
		p.observe(EventCacheWriteFailed)
	}
	return result.Str, err
}

// A Firestore read or commit can finish its Redis write after a newer commit.
// Compare against both copies before publishing either, so a late Go writer
// cannot bring back the previous release. Python uses these same keys directly.
const rememberPointer = `
local function generation(key)
  local raw = redis.call("GET", key)
  if not raw then return 0 end
  local ok, value = pcall(cjson.decode, raw)
  if not ok or type(value) ~= "table" or type(value.pointer) ~= "table" then return 0 end
  local number = value.pointer.generation
  if type(number) ~= "number" and type(number) ~= "string" then return 0 end
  return tonumber(number) or 0, raw, value.pending
end
local next = tonumber(ARGV[2])
local live, liveRaw, livePending = generation(KEYS[1])
local lkg, lkgRaw, lkgPending = generation(KEYS[2])
if lkg > next and lkg > live then return lkgRaw end
if live > next then return liveRaw end
if cjson.decode(ARGV[1]).pending then
  if live == next and liveRaw and not livePending then return liveRaw end
  if lkg == next and lkgRaw and not lkgPending then return lkgRaw end
end
redis.call("SET", KEYS[1], ARGV[1], "EX", ARGV[3])
redis.call("SET", KEYS[2], ARGV[1], "EX", ARGV[4])
return 1
`
