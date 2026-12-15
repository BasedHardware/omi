package homemode

import (
	"container/list"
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

// Python's bounds: the client-marker and Home-cutoff memos hold 50,000 owners
// (beta_client_marker._MEMO_MAX, client_capability._MAX_ENTRIES, home_visibility_index._CACHE_SIZE),
// cohort membership 4,096 (rollout_cohorts.MAX_USERS).
const (
	ownerMemo  = 50_000
	memberMemo = 4096
)

// Caches are homemode's per-process memos: client markers, cohort membership and Home cutoffs,
// keyed by owner id. They hold admission flags and timestamps, never conversation content.
// Make one per process with NewCaches and pass it to every ReadFacts call; it is safe for
// concurrent use. A failed cutoff read is not cached; everything else is, as in Python.
type Caches struct {
	seen    *ttlCache[bool]
	capable *ttlCache[bool]
	members *ttlCache[membership]
	// cutoffs are stored cutoffs; missing are owners Python refused a cutoff for, its separate
	// _Cutoffs.refused map.
	cutoffs *ttlCache[time.Time]
	missing *ttlCache[bool]
}

// NewCaches makes the caches at Python's bounds and eviction: the marker memos and the refused
// cutoffs start over when full; membership and stored cutoffs evict the least recently used.
func NewCaches() *Caches { return newCaches(ownerMemo, memberMemo, ownerMemo) }

func newCaches(markers, members, cutoffs int) *Caches {
	return &Caches{
		seen:    newTTLCache[bool](markers, false),
		capable: newTTLCache[bool](markers, false),
		members: newTTLCache[membership](members, true),
		cutoffs: newTTLCache[time.Time](cutoffs, true),
		missing: newTTLCache[bool](cutoffs, false),
	}
}

type membership struct {
	flags map[string]map[string]bool // environment -> cohort -> member
	known bool
}

func (c *Caches) cutoff(owner string, now time.Time) (stored time.Time, missing, hit bool) {
	if stored, hit = c.cutoffs.get(owner, now); hit {
		return stored, false, true
	}
	_, missing = c.missing.get(owner, now)
	return time.Time{}, missing, missing
}

func (c *Caches) putCutoff(owner string, stored time.Time) {
	c.cutoffs.put(owner, stored, time.Time{})
}

func (c *Caches) putCutoffMissing(owner string, now time.Time) {
	c.missing.put(owner, true, now.Add(missingCutoffTTL))
}

// ttlCache is a bounded map whose entries expire at a set time; a zero time never expires.
// When full it starts over, as Python's marker memos do, or with lru evicts the entry read or
// written longest ago, as Python's OrderedDict memos do.
type ttlCache[V any] struct {
	mu      sync.Mutex
	size    int
	lru     bool
	order   *list.List // keys, most recent at the front; lru only
	entries map[string]ttlEntry[V]
}

type ttlEntry[V any] struct {
	value V
	until time.Time
	at    *list.Element
}

func newTTLCache[V any](size int, lru bool) *ttlCache[V] {
	return &ttlCache[V]{size: size, lru: lru, order: list.New(), entries: map[string]ttlEntry[V]{}}
}

func (c *ttlCache[V]) get(key string, now time.Time) (V, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.entries[key]
	if !ok || (!e.until.IsZero() && !now.Before(e.until)) {
		var zero V
		return zero, false
	}
	if c.lru {
		c.order.MoveToFront(e.at)
	}
	return e.value, true
}

func (c *ttlCache[V]) put(key string, value V, until time.Time) {
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.entries[key]
	switch {
	case ok && c.lru:
		c.order.MoveToFront(e.at)
	case !ok && c.lru:
		if len(c.entries) >= c.size {
			if oldest, isKey := c.order.Remove(c.order.Back()).(string); isKey {
				delete(c.entries, oldest)
			}
		}
		e.at = c.order.PushFront(key)
	case !ok && len(c.entries) >= c.size:
		clear(c.entries)
	}
	c.entries[key] = ttlEntry[V]{value: value, until: until, at: e.at}
}
