package githubreleases_test

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

type stepClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *stepClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *stepClock) After(time.Duration) <-chan time.Time { return make(chan time.Time) }

func (c *stepClock) advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

type live struct{ err error }

func (l live) Err() error { return l.err }

type github struct {
	server   *httptest.Server
	requests atomic.Int64
	mu       sync.Mutex
	headers  []http.Header
}

// newGitHub serves respond(page) for each page request and records what was asked.
func newGitHub(t *testing.T, respond func(page int) (status int, body string)) *github {
	t.Helper()
	g := &github{}
	g.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		g.requests.Add(1)
		g.mu.Lock()
		g.headers = append(g.headers, r.Header.Clone())
		g.mu.Unlock()
		if r.URL.Path != "/repos/BasedHardware/omi/releases" || r.URL.Query().Get("per_page") != "100" {
			t.Errorf("unexpected request %s", r.URL.String())
		}
		page, err := strconv.Atoi(r.URL.Query().Get("page"))
		if err != nil {
			t.Errorf("page is not a number: %s", r.URL.RawQuery)
		}
		status, body := respond(page)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		if _, err := w.Write([]byte(body)); err != nil {
			t.Errorf("write: %v", err)
		}
	}))
	t.Cleanup(g.server.Close)
	return g
}

func (g *github) client(t *testing.T, token string, c *stepClock) *githubreleases.Client {
	t.Helper()
	client, err := githubreleases.New(githubreleases.Config{Base: g.server.URL, Token: token}, safehttp.NewBreakers(c), c)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	return client
}

func newClock() *stepClock { return &stepClock{now: time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)} }

// pageOf builds a page of n synthetic releases; every fifth one is firmware.
func pageOf(t *testing.T, page, n int) string {
	t.Helper()
	releases := make([]map[string]any, 0, n)
	for i := range n {
		tag := "v0." + strconv.Itoa(page) + "." + strconv.Itoa(i) + "+" + strconv.Itoa(page*1000+i) + "-macos"
		if i%5 == 0 {
			tag = "Omi_CV1_v" + strconv.Itoa(page) + "." + strconv.Itoa(i)
		}
		releases = append(releases, map[string]any{"tag_name": tag, "published_at": "2026-12-01T00:00:00Z"})
	}
	data, err := json.Marshal(releases)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func recorded(t *testing.T) string {
	t.Helper()
	data, err := os.ReadFile("testdata/releases_page.json")
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func TestListKeepsTheReleasesOfOneFeedFromARecordedPageAndSendsNoTokenWithoutOne(t *testing.T) {
	t.Parallel()
	page := recorded(t)
	g := newGitHub(t, func(int) (int, string) { return 200, page })
	listing := g.client(t, "", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
	if listing.Outcome != rules.FetchComplete || len(listing.Raw) != 1 || g.requests.Load() != 1 {
		t.Fatalf("outcome=%d kept=%d requests=%d", listing.Outcome, len(listing.Raw), g.requests.Load())
	}
	var kept struct {
		Tag string `json:"tag_name"`
	}
	if err := json.Unmarshal(listing.Raw[0], &kept); err != nil || kept.Tag != "Omi_CV1_v3.0.26" {
		t.Fatalf("kept %q (%v)", kept.Tag, err)
	}
	if !json.Valid(listing.Raw[0]) || len(listing.Raw[0]) < 1000 {
		t.Error("a kept release must be GitHub's own bytes, whole")
	}
	header := g.headers[0]
	if header.Get("Accept") != "application/vnd.github+json" || header.Get("X-GitHub-Api-Version") != "2022-11-28" || header.Get("Authorization") != "" {
		t.Errorf("headers: %v", header)
	}
	desktop := g.client(t, "", newClock()).List(t.Context(), live{}, rules.DesktopTag)
	if desktop.Outcome != rules.FetchComplete || len(desktop.Raw) != 3 {
		t.Errorf("desktop feed: outcome=%d kept=%d", desktop.Outcome, len(desktop.Raw))
	}
}

func TestListSendsTheTokenAsABearerWhenConfigured(t *testing.T) {
	t.Parallel()
	g := newGitHub(t, func(int) (int, string) { return 200, `[{"tag_name":"Omi_CV1_v1.0"}]` })
	g.client(t, "token-for-test", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
	if got := g.headers[0].Get("Authorization"); got != "Bearer token-for-test" {
		t.Errorf("Authorization = %q", got)
	}
}

func TestListReadsPagesUntilAShortOne(t *testing.T) {
	t.Parallel()
	sizes := map[int]int{1: 100, 2: 100, 3: 30}
	g := newGitHub(t, func(page int) (int, string) { return 200, pageOf(t, page, sizes[page]) })
	listing := g.client(t, "", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
	if listing.Outcome != rules.FetchComplete || len(listing.Raw) != 20+20+6 || g.requests.Load() != 3 {
		t.Errorf("outcome=%d kept=%d requests=%d", listing.Outcome, len(listing.Raw), g.requests.Load())
	}
}

func TestAnEmptyPageEndsTheListAndNothingMatchingIsEmpty(t *testing.T) {
	t.Parallel()
	g := newGitHub(t, func(page int) (int, string) {
		if page == 1 {
			return 200, pageOf(t, 1, 100)
		}
		return 200, `[]`
	})
	none := func(string) bool { return false }
	listing := g.client(t, "", newClock()).List(t.Context(), live{}, none)
	if listing.Outcome != rules.FetchEmpty || listing.Raw != nil || g.requests.Load() != 2 {
		t.Errorf("outcome=%d kept=%d requests=%d", listing.Outcome, len(listing.Raw), g.requests.Load())
	}
}

func TestAPageThatFailsAfterEarlierPagesFailsTheRefreshAndCarriesWhatWasRead(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		status int
		body   string
		want   rules.FetchCause
	}{
		{"a server error", 502, `{"message":"bad gateway"}`, rules.CauseStatus},
		{"a secondary rate limit", 403, `{"message":"rate limit"}`, rules.CauseRateLimited},
		{"too many requests", 429, `{}`, rules.CauseRateLimited},
		{"a 200 cut short", 200, `[{"tag_name":"Omi_CV1_v9.9"`, rules.CauseTransport},
		{"a 200 that is not JSON", 200, `<html>`, rules.CauseNotJSON},
		{"junk after a valid release", 200, `[{"tag_name":"Omi_CV1_v3.0.24"},"junk"]`, rules.CauseNotJSON},
		{"null tag", 200, `[{"tag_name":null}]`, rules.CauseNotJSON},
		{"missing tag", 200, `[{}]`, rules.CauseNotJSON},
		{"numeric tag", 200, `[{"tag_name":42}]`, rules.CauseNotJSON},
		{"null release", 200, `[null]`, rules.CauseNotJSON},
	}
	const first = 20 // page 1's firmware tags
	for _, c := range cases {
		g := newGitHub(t, func(page int) (int, string) {
			if page == 1 {
				return 200, pageOf(t, 1, 100)
			}
			return c.status, c.body
		})
		listing := g.client(t, "", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
		// Python keeps what the earlier pages collected (U1); the store decides whether to serve it.
		if listing.Outcome != rules.FetchFailed || len(listing.Raw) != first || listing.Cause != c.want {
			t.Errorf("%s: outcome=%d kept=%d cause=%q, want failed with page 1's %d and %q", c.name, listing.Outcome, len(listing.Raw), listing.Cause, first, c.want)
		}
	}
}

func TestNonListPageFailsRefresh(t *testing.T) {
	t.Parallel()
	g := newGitHub(t, func(page int) (int, string) {
		if page == 1 {
			return 200, pageOf(t, 1, 100)
		}
		return 200, `{"message":"moved"}`
	})
	listing := g.client(t, "", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
	if listing.Outcome != rules.FetchFailed || listing.Cause != rules.CauseNotJSON || len(listing.Raw) == 0 || g.requests.Load() != 2 {
		t.Errorf("outcome=%d kept=%d requests=%d, want failure with partial results from page 1", listing.Outcome, len(listing.Raw), g.requests.Load())
	}
}

func TestThePageCapIsReportedAsCappedAndStopsAsking(t *testing.T) {
	t.Parallel()
	g := newGitHub(t, func(page int) (int, string) { return 200, pageOf(t, page, 100) })
	listing := g.client(t, "", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
	if listing.Outcome != rules.FetchCapped || g.requests.Load() != rules.ReleaseListMaxPages || len(listing.Raw) != 20*rules.ReleaseListMaxPages {
		t.Errorf("outcome=%d requests=%d kept=%d", listing.Outcome, g.requests.Load(), len(listing.Raw))
	}
}

func TestFiveFailedRefreshesOpenTheBreakerAndGitHubIsNotAskedUntilItRecovers(t *testing.T) {
	t.Parallel()
	var healthy atomic.Bool
	g := newGitHub(t, func(int) (int, string) {
		if healthy.Load() {
			return 200, `[{"tag_name":"Omi_CV1_v1.0"}]`
		}
		return 500, `{}`
	})
	c := newClock()
	client := g.client(t, "", c)
	for range 5 {
		if listing := client.List(t.Context(), live{}, rules.FirmwareTag); listing.Cause != rules.CauseStatus {
			t.Fatalf("cause=%q", listing.Cause)
		}
	}
	if listing := client.List(t.Context(), live{}, rules.FirmwareTag); listing.Cause != rules.CauseBreakerOpen || listing.Outcome != rules.FetchFailed {
		t.Errorf("sixth refresh: %+v", listing)
	}
	if g.requests.Load() != 5 {
		t.Errorf("GitHub was asked %d times, want 5", g.requests.Load())
	}
	healthy.Store(true)
	c.advance(31 * time.Second)
	if listing := client.List(t.Context(), live{}, rules.FirmwareTag); listing.Outcome != rules.FetchComplete || g.requests.Load() != 6 {
		t.Errorf("after recovery: outcome=%d requests=%d", listing.Outcome, g.requests.Load())
	}
}

func TestARefreshForARequestThatEndedAsksNothingAndDoesNotCountAgainstGitHub(t *testing.T) {
	t.Parallel()
	g := newGitHub(t, func(int) (int, string) { return 200, `[]` })
	client := g.client(t, "", newClock())
	for range 10 {
		listing := client.List(t.Context(), live{err: errors.New("ended")}, rules.FirmwareTag)
		if listing.Outcome != rules.FetchFailed || listing.Cause != rules.CauseCancelled {
			t.Fatalf("%+v", listing)
		}
	}
	if g.requests.Load() != 0 {
		t.Errorf("GitHub was asked %d times", g.requests.Load())
	}
	if listing := client.List(t.Context(), live{}, func(string) bool { return true }); listing.Cause == rules.CauseBreakerOpen {
		t.Error("cancelled refreshes must not open the breaker")
	}
}

func TestARequestThatEndsWhileAPageIsInFlightIsCancelledNotAGitHubFailure(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	g := newGitHub(t, func(page int) (int, string) {
		if page == 1 {
			return 200, pageOf(t, 1, 100)
		}
		cancel() // the caller goes away while page 2 is being answered
		time.Sleep(50 * time.Millisecond)
		return 200, pageOf(t, 2, 10)
	})
	client := g.client(t, "", newClock())
	listing := client.List(ctx, live{}, rules.FirmwareTag)
	if listing.Outcome != rules.FetchFailed || listing.Cause != rules.CauseCancelled || listing.Raw != nil {
		t.Fatalf("outcome=%d cause=%q kept=%d, want cancelled with nothing", listing.Outcome, listing.Cause, len(listing.Raw))
	}
}

func TestNullPageFailsButEmptyListEndsPagination(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		body   string
		failed bool
	}{{"null", true}, {"[]", false}} {
		g := newGitHub(t, func(int) (int, string) { return 200, tc.body })
		listing := g.client(t, "", newClock()).List(t.Context(), live{}, rules.FirmwareTag)
		if (listing.Outcome == rules.FetchFailed) != tc.failed {
			t.Errorf("body=%s outcome=%d", tc.body, listing.Outcome)
		}
	}
}

func TestOneReleaseIsReadByItsExactTagAndAMissingOneDoesNotOpenTheBreaker(t *testing.T) {
	const tag = "v0.12.600+12600-macos"
	c := newClock()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path != "/repos/BasedHardware/omi/releases/tags/"+tag {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if _, err := w.Write([]byte(`{"tag_name":"` + tag + `"}`)); err != nil {
			t.Errorf("write: %v", err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := githubreleases.New(githubreleases.Config{Base: server.URL}, safehttp.NewBreakers(c), c)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	for range 20 {
		if raw, found := client.ByTag(t.Context(), "v0.0.0+0-macos"); found {
			t.Fatalf("found %s", raw)
		}
	}
	if raw, found := client.ByTag(t.Context(), tag); !found || string(raw) != `{"tag_name":"`+tag+`"}` {
		t.Errorf("ByTag = %s, %t", raw, found)
	}
	server.Close()
	if _, found := client.ByTag(t.Context(), tag); found {
		t.Error("an unreachable GitHub answered")
	}
}
