// Package appsstore implements the apps catalog's ports: the shared catalog over the Redis
// cache Python also reads and Firestore's plugins_data, the viewer's own slice, the Redis
// counters and reviews, and the creators' account-deletion markers. It owns freshness: a
// process snapshot of the catalog with an explicit age, and a short memory of markers.
package appsstore

import (
	"encoding/base64"
	"errors"
	"fmt"
	"sync"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// The stores' names, exactly Python's (backend/database/apps.py, backend/database/redis_db.py).
const (
	appsCollection    = "plugins_data"
	testersCollection = "testers"
	publicCacheName   = "get_public_approved_apps_data:v2"
	popularCacheName  = "get_popular_apps_data:v2"
)

// The lifetimes, Python's.
const (
	// SnapshotTTL is how long a process serves its copy of the catalog before reloading.
	SnapshotTTL = 30 * time.Second
	// MarkerTTL is how long a creator's deletion marker is remembered.
	MarkerTTL       = 30 * time.Second
	publicCacheTTL  = 10 * time.Minute
	popularCacheTTL = 30 * time.Minute
	// scanPage is the most documents one Firestore page returns.
	scanPage = 500
	// idsPerQuery is the most ids one Firestore "in" filter takes.
	idsPerQuery = 30
	// keysPerRead is the most keys one MGET names.
	keysPerRead = 500
)

// Store implements appscatalog's Catalog, Viewer, Signals and Creators.
type Store struct {
	docs    *docstore.Store
	redis   *redisx.Client
	clock   clock.Clock
	public  *slot
	popular *slot

	markersMu sync.Mutex
	markers   map[string]marker
	// cacheWriteFailures counts catalog cache writes that failed; the response is served
	// from Firestore regardless, as Python's fail-open cache write does.
	cacheWriteFailures atomic.Int64
}

var (
	_ appscatalog.Catalog  = (*Store)(nil)
	_ appscatalog.Viewer   = (*Store)(nil)
	_ appscatalog.Signals  = (*Store)(nil)
	_ appscatalog.Creators = (*Store)(nil)
)

// New returns the adapter over a Firestore store and a Redis client.
func New(docs *docstore.Store, redis *redisx.Client, c clock.Clock) *Store {
	return &Store{
		docs: docs, redis: redis, clock: c, markers: map[string]marker{},
		public: newSlot(slotSpec{
			cacheKey: cacheKey(publicCacheName), ttl: publicCacheTTL,
			filters: []docstore.Filter{{Field: "approved", Operator: "==", Value: true}, {Field: "private", Operator: "==", Value: false}},
		}),
		popular: newSlot(slotSpec{
			cacheKey: cacheKey(popularCacheName), ttl: popularCacheTTL,
			filters: []docstore.Filter{{Field: "approved", Operator: "==", Value: true}, {Field: "is_popular", Operator: "==", Value: true}},
		}),
	}
}

// CacheWriteFailures reports how many catalog cache writes have failed since start.
func (s *Store) CacheWriteFailures() int64 { return s.cacheWriteFailures.Load() }

// cacheKey is Python's generic cache key: "cache:" and the base64 of the name.
func cacheKey(name string) string {
	return "cache:" + base64.StdEncoding.EncodeToString([]byte(name))
}

// cacheDown marks a failed read of the shared catalog cache.
func cacheDown(err error) error {
	return fmt.Errorf("%w: %w", appscatalog.ErrCacheUnavailable, err)
}

// signalsDown marks a failed read of a counter, a review or a per-user Redis key.
func signalsDown(err error) error {
	return fmt.Errorf("%w: %w", appscatalog.ErrSignalsUnavailable, err)
}

var errNoTenant = errors.New("appsstore: the call has no tenant")
