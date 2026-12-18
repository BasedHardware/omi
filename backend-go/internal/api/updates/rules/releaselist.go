package rules

import (
	"encoding/json"
	"time"
)

// Cache lifetimes of a release list. The live copy is short; the last-known-good copy
// outlives a day-long GitHub incident.
const (
	ReleaseListLiveTTL     = 300 * time.Second
	ReleaseListNegativeTTL = 60 * time.Second
	ReleaseListLastGoodTTL = 24 * time.Hour
	// ReleaseListMaxPages bounds one refresh; at 100 releases a page that is 2 000 releases.
	ReleaseListMaxPages = 20
	// PointerLiveTTL and PointerLastGoodTTL are the lifetimes of a cached channel pointer.
	PointerLiveTTL     = 300 * time.Second
	PointerLastGoodTTL = 30 * 24 * time.Hour
)

// Fetch says how a refresh of the release list from GitHub ended. The set is closed.
type Fetch uint8

// The fetch outcomes.
const (
	// FetchComplete: every page arrived and at least one release matched.
	FetchComplete Fetch = iota + 1
	// FetchCapped: the page cap was reached with a full last page, so older releases exist
	// that were not read. The list is usable; the cap needs raising.
	FetchCapped
	// FetchEmpty: every page arrived and no release matched.
	FetchEmpty
	// FetchFailed: some page did not arrive. What was collected before it is partial: it is
	// never recorded as last good, and it is served only when no last good list exists, as
	// Python does (utils/github_releases.py).
	FetchFailed
)

// Fetches lists every Fetch value.
func Fetches() []Fetch { return []Fetch{FetchComplete, FetchCapped, FetchEmpty, FetchFailed} }

// FetchCause says why a refresh failed. The set is closed; it is what an operator is alerted
// with, so it carries nothing from the remote response.
type FetchCause string

// The fetch causes.
const (
	CauseNone FetchCause = ""
	// CauseBreakerOpen: GitHub was not asked because recent calls failed.
	CauseBreakerOpen FetchCause = "breaker_open"
	// CauseTransport: no complete response arrived.
	CauseTransport FetchCause = "transport"
	// CauseRateLimited: GitHub answered 403 or 429.
	CauseRateLimited FetchCause = "rate_limited"
	// CauseStatus: GitHub answered another status that is not 200.
	CauseStatus FetchCause = "status"
	// CauseNotJSON: GitHub answered 200 with a body that is not JSON. (JSON that is not a list
	// ends the list, as in Python.)
	CauseNotJSON FetchCause = "not_json"
	// CauseCancelled: the request the refresh was for ended first.
	CauseCancelled FetchCause = "cancelled"
)

// FetchCauses lists every FetchCause value.
func FetchCauses() []FetchCause {
	return []FetchCause{
		CauseNone, CauseBreakerOpen, CauseTransport, CauseRateLimited, CauseStatus, CauseNotJSON, CauseCancelled,
	}
}

// Refresh is the result of one refresh of a release list from GitHub.
type Refresh struct {
	Outcome Fetch
	// Raw holds each kept release exactly as GitHub sent it, so a cache shared with another
	// runtime keeps fields this module does not read. For FetchFailed it is what the pages
	// read before the failure kept, possibly nothing.
	Raw []json.RawMessage
	// Cause is set when Outcome is FetchFailed.
	Cause FetchCause
}

// ListSource says which release list a request is answered from. The set is closed.
type ListSource uint8

// The list sources.
const (
	// ListFresh: the list just fetched.
	ListFresh ListSource = iota + 1
	// ListLastGood: the last complete list, because the refresh did not produce one.
	ListLastGood
	// ListEmpty: GitHub answered and has nothing; that is an answer.
	ListEmpty
	// ListPartial: a failed refresh with no last-known-good list serves what it collected,
	// possibly nothing, as Python does: cached briefly under the live key, never recorded as
	// last good.
	ListPartial
)

// ListSources lists every ListSource value.
func ListSources() []ListSource {
	return []ListSource{ListFresh, ListLastGood, ListEmpty, ListPartial}
}

// ListPlan is what to serve and what to cache after a refresh.
type ListPlan struct {
	Serve ListSource
	// LiveTTL is how long to cache what is served under the live key; zero means do not.
	LiveTTL time.Duration
	// StoreLastGood says to record the fetched list as the new last-known-good, with its time.
	StoreLastGood bool
}

// PlanReleaseList decides what a refresh means. Only a complete list is ever recorded as
// good. A failed refresh serves the last good list, briefly cached so GitHub is not asked on
// every request; with no last good list it serves what it collected, briefly cached, as Python
// does (utils/github_releases.py: the 60 s write of `collected` and its return).
func PlanReleaseList(fetch Fetch, hasLastGood bool) ListPlan {
	switch fetch {
	case FetchComplete, FetchCapped:
		return ListPlan{Serve: ListFresh, LiveTTL: ReleaseListLiveTTL, StoreLastGood: true}
	case FetchEmpty:
		if hasLastGood {
			return ListPlan{Serve: ListLastGood, LiveTTL: ReleaseListNegativeTTL}
		}
		return ListPlan{Serve: ListEmpty, LiveTTL: ReleaseListNegativeTTL}
	case FetchFailed:
		if hasLastGood {
			return ListPlan{Serve: ListLastGood, LiveTTL: ReleaseListNegativeTTL}
		}
		return ListPlan{Serve: ListPartial, LiveTTL: ReleaseListNegativeTTL}
	}
	return ListPlan{Serve: ListPartial, LiveTTL: ReleaseListNegativeTTL}
}

// ClassifyPages turns the facts of a paginated refresh into its outcome. matched is how
// many releases passed the tag filter; lastPageFull says the final page read held a full
// page, so more may follow.
func ClassifyPages(failed bool, pagesRead int, lastPageFull bool, matched int) Fetch {
	switch {
	case failed:
		return FetchFailed
	case matched == 0:
		return FetchEmpty
	case pagesRead >= ReleaseListMaxPages && lastPageFull:
		return FetchCapped
	}
	return FetchComplete
}

// LastGoodAge is how old the served last-known-good list is. known is false when the time
// it was recorded is absent or unreadable: the age is then unknown, not zero.
func LastGoodAge(recordedAt string, now time.Time) (age time.Duration, known bool) {
	recorded, err := time.Parse(time.RFC3339Nano, recordedAt)
	if err != nil {
		return 0, false
	}
	return max(0, now.Sub(recorded)), true
}

// Miss says why a channel has no pointer release. The set is closed.
type Miss string

// The misses.
const (
	// MissAbsent: there is no pointer document.
	MissAbsent Miss = "pointer_missing"
	// MissInvalid: the pointer or its manifest could not be read or does not validate.
	MissInvalid Miss = "pointer_invalid"
	// MissLastGoodInvalid: the last-known-good copy does not validate either.
	MissLastGoodInvalid Miss = "lkg_invalid"
)

// Misses lists every Miss value.
func Misses() []Miss { return []Miss{MissAbsent, MissInvalid, MissLastGoodInvalid} }

// PointerRelease is a channel pointer together with the manifest it names.
type PointerRelease struct {
	Pointer  Pointer
	Manifest Manifest
}

// CachedPointerValid checks a cached pointer release before it is served: it must be for
// this platform and channel and name its own manifest.
func CachedPointerValid(platform Platform, channel Channel, pointerPlatform, pointerChannel, pointerReleaseID string, manifest Manifest) bool {
	return pointerPlatform == string(platform) && pointerChannel == string(channel) && pointerReleaseID == manifest.ReleaseID()
}

// AcceptCached reports whether a cached pointer may be served by a replica that has already
// seen generation floor for the channel. A cache entry older than what this replica served
// was written by a reader that lost a race with a pointer move, and is re-read instead.
func AcceptCached(cachedGeneration, floor int64) bool { return cachedGeneration >= floor }

// PointerEntry turns a pointer release into the live entry served for its channel. The
// publication time is the manifest's published_at, or its created_at when it has none.
func PointerEntry(release PointerRelease, channel Channel, source Source) Entry {
	manifest := release.Manifest
	published := manifest.text("published_at")
	if published == "" {
		published = manifest.text("created_at")
	}
	var changelog []string
	if items, ok := manifest.fields["changelog"].([]any); ok {
		for _, item := range items {
			if text, isText := item.(string); isText {
				changelog = append(changelog, text)
			}
		}
	}
	assets := []Asset{{Name: assetSparkleZip, URL: manifest.text("zip_url")}}
	if dmg := manifest.text("dmg_url"); dmg != "" {
		assets = append(assets, Asset{Name: assetDMG, URL: dmg})
	}
	return Entry{
		Channel: channel,
		Source:  source,
		Release: Release{Tag: manifest.ReleaseID(), PublishedAt: published, Assets: assets},
		Version: DesktopVersion{
			Version: manifest.Version(), Build: pyIntText(manifest.BuildNumber()), Tag: manifest.ReleaseID(),
		},
		EdSignature: manifest.text("ed_signature"),
		Changelog:   changelog,
		Mandatory:   boolOf(manifest.fields["mandatory"]),
	}
}
