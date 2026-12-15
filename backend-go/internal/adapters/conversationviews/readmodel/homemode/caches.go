package homemode

import (
	"sync"
	"time"
)

// The lifetimes of Python's per-process memos, which Go copies so that it bills no more reads.
const (
	// beta_client_marker.SEEN_CACHE_SECONDS and client_capability.READ_CACHE_SECONDS. Both cache
	// a present and an absent marker, and a Redis fault as absent.
	markerTTL = 120 * time.Second
	// utils/rollout_cohorts.TTL_SECONDS (_TTLReads): the membership map, an absent document as
	// no memberships, and a failed or malformed read as unknown.
	membershipTTL = 60 * time.Second
	// home_visibility_index._REFUSAL_RETRY_SECONDS. Python never caches a missing cutoff (it
	// creates one, then caches that for good); it holds a cutoff it could not certify for this
	// long. Go holds a missing one as long, so an owner without a cutoff is not one read per
	// request. A stored cutoff never changes, so it is held until evicted, as in Python.
	missingCutoffTTL = 600 * time.Second
)

// Caches are homemode's per-process memos: client markers, cohort membership and Home cutoffs,
// keyed by owner id. They hold admission flags and timestamps, never conversation content.
// Make one per process with NewCaches and pass it to every ReadFacts call; it is safe for
// concurrent use. A failed cutoff read is not cached; everything else is, as in Python.
type Caches struct {
	seen    *ttlCache[bool]
	capable *ttlCache[bool]
	members *ttlCache[membership]
	cutoffs *ttlCache[cutoffEntry]
}

// NewCaches makes the caches, each holding at most size owners. Python bounds its marker and
// cutoff memos at 50,000 owners and its membership cache at 4,096.
func NewCaches(size int) *Caches {
	return &Caches{
		seen:    newTTLCache[bool](size),
		capable: newTTLCache[bool](size),
		members: newTTLCache[membership](size),
		cutoffs: newTTLCache[cutoffEntry](size),
	}
}

type membership struct {
	flags map[string]map[string]bool // environment -> cohort -> member
	known bool
}

type cutoffEntry struct {
	stored  time.Time
	missing bool
}

func (c *Caches) cutoff(owner string, now time.Time) (stored time.Time, missing, hit bool) {
	e, hit := c.cutoffs.get(owner, now)
	return e.stored, e.missing, hit
}

func (c *Caches) putCutoff(owner string, stored time.Time) {
	c.cutoffs.put(owner, cutoffEntry{stored: stored}, time.Time{})
}

func (c *Caches) putCutoffMissing(owner string, now time.Time) {
	c.cutoffs.put(owner, cutoffEntry{missing: true}, now.Add(missingCutoffTTL))
}

// ttlCache is a bounded map whose entries expire at a set time; a zero time never expires.
// When full it starts over, as Python's marker memos do.
type ttlCache[V any] struct {
	mu      sync.Mutex
	size    int
	entries map[string]ttlEntry[V]
}

type ttlEntry[V any] struct {
	value V
	until time.Time
}

func newTTLCache[V any](size int) *ttlCache[V] {
	return &ttlCache[V]{size: size, entries: map[string]ttlEntry[V]{}}
}

func (c *ttlCache[V]) get(key string, now time.Time) (V, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.entries[key]
	if !ok || (!e.until.IsZero() && !now.Before(e.until)) {
		var zero V
		return zero, false
	}
	return e.value, true
}

func (c *ttlCache[V]) put(key string, value V, until time.Time) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if _, ok := c.entries[key]; !ok && len(c.entries) >= c.size {
		clear(c.entries)
	}
	c.entries[key] = ttlEntry[V]{value: value, until: until}
}
