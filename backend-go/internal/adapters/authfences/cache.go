package authfences

import (
	"context"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	cacheTTL    = 30 * time.Second
	cacheSize   = 1024
	readTimeout = 2 * time.Second
)

type stateCache struct {
	store     StateStore
	clock     clock.Clock
	reads     *prometheus.CounterVec
	evictions prometheus.Counter

	mu      sync.Mutex
	entries map[tenantID]*cacheEntry
	newest  *cacheEntry
	oldest  *cacheEntry
	pending map[tenantID]*stateRead
}

type cacheEntry struct {
	uid          tenantID
	state        rules.State
	expires      time.Time
	newer, older *cacheEntry
}

// stateRead is published to waiters by closing done under the cache lock.
type stateRead struct {
	done  chan struct{}
	state rules.State
}

type tenantID string

type tenantRead struct {
	err func() error
	uid tenantID
}

func (l tenantRead) Err() error     { return l.err() }
func (l tenantRead) Tenant() string { return string(l.uid) }

func newStateCache(store StateStore, c clock.Clock, reg prometheus.Registerer) (*stateCache, error) {
	cache := &stateCache{
		store: store, clock: c, entries: make(map[tenantID]*cacheEntry), pending: make(map[tenantID]*stateRead),
		reads: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "apid_byok_state_reads_total", Help: "BYOK enrolment cache hits and reads by result.",
		}, []string{"result"}),
		evictions: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "apid_byok_cache_evictions_total", Help: "BYOK enrolments evicted to keep the cache within capacity.",
		}),
	}
	metrics := prometheus.NewRegistry()
	for _, collector := range []prometheus.Collector{cache.reads, cache.evictions} {
		if err := metrics.Register(collector); err != nil {
			return nil, err
		}
	}
	if err := reg.Register(metrics); err != nil {
		return nil, err
	}
	return cache, nil
}

func (c *stateCache) load(ctx context.Context, uid tenantID) rules.State {
	if ctx.Err() != nil {
		return rules.State{}
	}
	c.mu.Lock()
	if entry := c.entries[uid]; entry != nil {
		if c.clock.Now().Before(entry.expires) {
			c.unlink(entry)
			c.addNewest(entry)
			c.mu.Unlock()
			c.reads.WithLabelValues("hit").Inc()
			return entry.state
		}
		c.remove(entry)
	}
	if read := c.pending[uid]; read != nil {
		c.mu.Unlock()
		select {
		case <-read.done:
			return read.state
		case <-ctx.Done():
			return rules.State{}
		}
	}
	read := &stateRead{done: make(chan struct{})}
	c.pending[uid] = read
	c.mu.Unlock()

	return c.fetch(ctx, uid, read)
}

func (c *stateCache) fetch(ctx context.Context, uid tenantID, read *stateRead) rules.State {
	ctx, cancel := context.WithTimeout(ctx, readTimeout)
	defer cancel()
	state, err := c.store.BYOKState(ctx, tenantRead{err: ctx.Err, uid: uid})
	if err == nil {
		err = ctx.Err()
	}
	switch {
	case err != nil:
		c.reads.WithLabelValues("error").Inc()
	case state.Malformed:
		c.reads.WithLabelValues("malformed").Inc()
	default:
		c.reads.WithLabelValues("miss").Inc()
	}

	c.mu.Lock()
	defer c.mu.Unlock()
	if c.pending[uid] == read {
		delete(c.pending, uid)
		if err == nil {
			read.state = state
			entry := &cacheEntry{uid: uid, state: state, expires: c.clock.Now().Add(cacheTTL)}
			c.entries[uid] = entry
			c.addNewest(entry)
			if len(c.entries) > cacheSize {
				c.remove(c.oldest)
				c.evictions.Inc()
			}
		}
	}
	close(read.done)
	return read.state
}

func (c *stateCache) addNewest(entry *cacheEntry) {
	entry.newer, entry.older = nil, c.newest
	if c.newest != nil {
		c.newest.newer = entry
	} else {
		c.oldest = entry
	}
	c.newest = entry
}

func (c *stateCache) unlink(entry *cacheEntry) {
	if entry.newer != nil {
		entry.newer.older = entry.older
	} else {
		c.newest = entry.older
	}
	if entry.older != nil {
		entry.older.newer = entry.newer
	} else {
		c.oldest = entry.newer
	}
}

func (c *stateCache) remove(entry *cacheEntry) {
	c.unlink(entry)
	delete(c.entries, entry.uid)
}

func (c *stateCache) invalidate(uid tenantID) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if entry := c.entries[uid]; entry != nil {
		c.remove(entry)
	}
	// Detach any older read so it cannot repopulate the cache after enrolment changes.
	delete(c.pending, uid)
}
