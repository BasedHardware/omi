package edge

import (
	"errors"
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mapQuery(pins, width, height string) request {
	return request{query: map[string][]string{"pins": {pins}, "width": {width}, "height": {height}}}
}

const unavailableBody = `{"detail":"Static map is temporarily unavailable"}`

func TestStaticMapServesACachedRenderWithoutTheLockOrTheProvider(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	key := mapCacheKey(rules.CacheKeyPayload([]rules.Pin{{Lat: 37.7749, Lng: -122.4194}}, 320, 200, rules.ThemeDark))
	r.cache.entries = map[string][]byte{key: []byte("png:cached")}
	res := r.do("GET", "/v1/static-map", mapQuery("37.7749,-122.4194", "320", "200"))
	if res.status != 200 || res.body != "png:cached" || res.header["Content-Type"] != "image/png" ||
		res.header["Cache-Control"] != "private, max-age=86400" {
		t.Fatalf("cached map = %d %q %v", res.status, res.body, res.header)
	}
	if r.maps.calls != 0 || r.cache.unlocks != 0 || r.cache.puts != 0 {
		t.Fatalf("a cache hit made %d provider calls, %d unlocks, %d writes; want none", r.maps.calls, r.cache.unlocks, r.cache.puts)
	}
}

func TestStaticMapRendersOnceCachesTheResultAndReleasesTheLock(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	first := r.do("GET", "/v1/static-map", mapQuery("37.7749,-122.4194", "320", "200"))
	second := r.do("GET", "/v1/static-map", mapQuery("37.7749,-122.4194", "320", "200"))
	if first.status != 200 || first.body != "png:rendered" || second.body != "png:rendered" {
		t.Fatalf("first = %d %q, second = %d %q", first.status, first.body, second.status, second.body)
	}
	if first.reason != ReasonMapRendered || second.reason != ReasonMapCacheHit {
		t.Fatalf("render and repeat reasons = %s, %s", first.reason, second.reason)
	}
	// The repeat is a cache hit: one paid call for two identical requests (D7).
	if r.maps.calls != 1 || r.cache.puts != 1 || r.cache.unlocks != 1 {
		t.Fatalf("%d provider calls, %d cache writes, %d unlocks; want 1, 1, 1", r.maps.calls, r.cache.puts, r.cache.unlocks)
	}
	want := RenderRequest{
		Pins: []rules.Pin{{Lat: 37.7749, Lng: -122.4194}}, Frame: rules.Frame{Center: rules.Pin{Lat: 37.7749, Lng: -122.4194}, Zoom: 15},
		Width: 320, Height: 200, Theme: rules.ThemeDark,
	}
	if fmt.Sprint(r.maps.last) != fmt.Sprint(want) {
		t.Fatalf("render request = %+v, want %+v", r.maps.last, want)
	}
}

func TestStaticMapRechecksTheCacheAfterTakingTheLock(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.cache.arriveAfter, r.cache.arriving = 2, []byte("png:from-previous-holder")
	res := r.do("GET", "/v1/static-map", mapQuery("1,1", "64", "64"))
	if res.body != "png:from-previous-holder" || r.maps.calls != 0 || r.cache.unlocks != 1 {
		t.Fatalf("map = %q with %d provider calls and %d unlocks; want the holder's render, 0 calls, the lock released", res.body, r.maps.calls, r.cache.unlocks)
	}
}

func TestStaticMapWaitsForTheLockHolderAndServesItsRender(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.cache.lock = LockHeld
	r.cache.arriveAfter, r.cache.arriving = 5, []byte("png:from-holder")
	res := r.do("GET", "/v1/static-map", mapQuery("1,1", "64", "64"))
	if res.status != 200 || res.body != "png:from-holder" || r.maps.calls != 0 || r.cache.unlocks != 0 {
		t.Fatalf("map = %d %q with %d provider calls and %d unlocks; want the holder's render and nothing else", res.status, res.body, r.maps.calls, r.cache.unlocks)
	}
}

func TestStaticMapRendersItselfWhenTheHolderNeverFinishes(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.cache.lock = LockHeld
	res := r.do("GET", "/v1/static-map", mapQuery("1,1", "64", "64"))
	// One read before the lock, then 60 polls 250 ms apart: the 15 s budget.
	if res.status != 200 || res.body != "png:rendered" || r.cache.gets != 1+renderPolls || r.maps.calls != 1 {
		t.Fatalf("map = %d %q after %d cache reads and %d provider calls", res.status, res.body, r.cache.gets, r.maps.calls)
	}
	if r.cache.unlocks != 0 || r.cache.puts != 1 {
		t.Fatalf("%d unlocks, %d cache writes; a waiter never releases a lock it does not hold, and caches its render", r.cache.unlocks, r.cache.puts)
	}
}

func TestStaticMapRendersAtOnceWhenTheLockStoreIsDown(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.cache.lock = LockUnavailable
	res := r.do("GET", "/v1/static-map", mapQuery("1,1", "64", "64"))
	if res.status != 200 || res.body != "png:rendered" || r.cache.gets != 1 || r.maps.calls != 1 || r.cache.unlocks != 0 {
		t.Fatalf("map = %d %q after %d cache reads; a broken lock store must not delay or fail the request", res.status, res.body, r.cache.gets)
	}
}

func TestStaticMapRenderFailuresAre502WithTheirReasonAndAreNeverCached(t *testing.T) {
	t.Parallel()
	cases := map[error]apix.Reason{
		ErrMapKeyMissing:          ReasonMapKeyMissing,
		ErrMapProviderUnreachable: ReasonMapProviderUnreachable,
		ErrMapProviderRejected:    ReasonMapProviderRejected,
		ErrMapProviderDegraded:    ReasonMapProviderDegraded,
		ErrMapRenderInvalid:       ReasonMapRenderInvalid,
	}
	for failure, reason := range cases {
		r := newRig(t)
		r.maps.err = fmt.Errorf("render: %w", failure)
		res := r.do("GET", "/v1/static-map", mapQuery("1,1", "64", "64"))
		if res.status != 502 || res.body != unavailableBody || res.reason != reason {
			t.Errorf("%v = %d %s %s; want 502 %s", failure, res.status, res.reason, res.body, reason)
		}
		if r.cache.puts != 0 || r.cache.unlocks != 1 {
			t.Errorf("%v: %d cache writes, %d unlocks; a failure is never cached and the lock is released", failure, r.cache.puts, r.cache.unlocks)
		}
	}
	r := newRig(t)
	r.maps.err = errors.New("an error the adapter did not classify")
	if res := r.do("GET", "/v1/static-map", mapQuery("1,1", "64", "64")); res.status != 500 || res.reason != apix.ReasonUnknown {
		t.Errorf("unclassified failure = %d %s; want it counted as unknown", res.status, res.reason)
	}
}

func TestStaticMapRefusesPinsThatDoNotFitBeforeAskingTheCache(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	res := r.do("GET", "/v1/static-map", mapQuery("85,0|-85,0", "64", "64"))
	if res.status != 502 || res.body != unavailableBody || res.reason != ReasonMapPinsDoNotFit {
		t.Fatalf("map = %d %s %s", res.status, res.reason, res.body)
	}
	if r.cache.gets != 0 || r.maps.calls != 0 {
		t.Fatalf("%d cache reads, %d provider calls; want none", r.cache.gets, r.maps.calls)
	}
}

func TestStaticMapRefusesMalformedPinsWith400(t *testing.T) {
	t.Parallel()
	for _, pins := range []string{"", "1,2,3", "91,0", "a,b"} {
		res := newRig(t).do("GET", "/v1/static-map", mapQuery(pins, "64", "64"))
		if res.status != 400 || res.body != `{"detail":"Invalid static map pin coordinates"}` || res.reason != ReasonMapPinsMalformed {
			t.Errorf("pins %q = %d %s", pins, res.status, res.body)
		}
	}
}

func TestStaticMapReportsEveryInvalidParameterAtOnce(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/static-map", request{query: map[string][]string{
		"width": {"63"}, "height": {"tall"}, "theme": {"blue"},
	}})
	want := []string{
		`missing@["query","pins"]`, `greater_than_equal@["query","width"]`,
		`int_parsing@["query","height"]`, `literal_error@["query","theme"]`,
	}
	if res.status != 422 || !equal(issues(t, res.body), want) {
		t.Fatalf("map = %d %s", res.status, res.body)
	}
}

func TestStaticMapScalesAnOversizedRequestToTheProviderLimitAndSharesItsCacheEntry(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.do("GET", "/v1/static-map", request{query: map[string][]string{
		"pins": {"1,1"}, "width": {"1280"}, "height": {"640"}, "theme": {"light"},
	}})
	if r.maps.last.Width != 640 || r.maps.last.Height != 320 || r.maps.last.Theme != rules.ThemeLight {
		t.Fatalf("render request = %+v; want 640x320 light", r.maps.last)
	}
	res := r.do("GET", "/v1/static-map", request{query: map[string][]string{
		"pins": {"1,1"}, "width": {"640"}, "height": {"320"}, "theme": {"light"},
	}})
	if res.body != "png:rendered" || r.maps.calls != 1 {
		t.Fatalf("the same map at half the size made %d provider calls; want the shared cache entry", r.maps.calls)
	}
}
