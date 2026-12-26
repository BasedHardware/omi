package appsstore

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// slotSpec says where one shared list lives.
type slotSpec struct {
	cacheKey string
	ttl      time.Duration
	filters  []docstore.Filter
}

// slot is one process's copy of a shared list. gate admits one loader at a time, so a
// reload is done once and the requests that arrive meanwhile wait for it. Published maps
// and slices are never changed: a reload replaces them.
type slot struct {
	spec      slotSpec
	gate      chan struct{}
	loadedAt  time.Time
	apps      []appscatalog.App
	reviewIDs []string
	installs  map[string]int64
	ratings   map[string]appscatalog.Rating
}

func newSlot(spec slotSpec) *slot { return &slot{spec: spec, gate: make(chan struct{}, 1)} }

// Public returns the approved public set.
func (s *Store) Public(ctx context.Context, call apix.Call, withReviews bool) (appscatalog.Snapshot, error) {
	return s.serve(ctx, call, s.public, withReviews)
}

// Popular returns the approved popular set, always with review aggregates.
func (s *Store) Popular(ctx context.Context, call apix.Call) (appscatalog.Snapshot, error) {
	return s.serve(ctx, call, s.popular, true)
}

// serve returns the slot's snapshot, reloading it when it is older than SnapshotTTL and
// adding review aggregates when first asked for them.
func (s *Store) serve(ctx context.Context, call apix.Call, sl *slot, withReviews bool) (appscatalog.Snapshot, error) {
	if err := call.Err(); err != nil {
		return appscatalog.Snapshot{}, err
	}
	select {
	case sl.gate <- struct{}{}:
	case <-ctx.Done():
		return appscatalog.Snapshot{}, ctx.Err()
	}
	defer func() { <-sl.gate }()
	now := s.clock.Now()
	if sl.installs == nil || now.Sub(sl.loadedAt) >= SnapshotTTL {
		if err := s.reload(ctx, sl, now); err != nil {
			return appscatalog.Snapshot{}, err
		}
	}
	if withReviews && sl.ratings == nil {
		ratings, err := s.ratings(ctx, sl.reviewIDs)
		if err != nil {
			return appscatalog.Snapshot{}, err
		}
		sl.ratings = ratings
	}
	snapshot := appscatalog.Snapshot{Apps: sl.apps, Installs: sl.installs, Age: now.Sub(sl.loadedAt)}
	if withReviews {
		snapshot.Ratings = sl.ratings
	}
	return snapshot, nil
}

// reload replaces the slot's content from the shared cache, or from Firestore on a miss.
// The slot is replaced only when everything was read.
func (s *Store) reload(ctx context.Context, sl *slot, now time.Time) error {
	records, hit, err := s.cached(ctx, sl.spec.cacheKey)
	if err != nil {
		return cacheDown(err)
	}
	if !hit {
		if records, err = s.scan(ctx, sl.spec.filters); err != nil {
			return err
		}
		for i, record := range records {
			records[i] = appscatalog.Reduce(record)
		}
		s.publish(ctx, sl.spec, records)
	}
	apps := build(records)
	ids := make([]string, 0, len(records))
	for _, row := range records {
		if id, ok := row["id"].(string); ok && id != "" {
			ids = append(ids, id)
		}
	}
	installs, err := s.installs(ctx, ids)
	if err != nil {
		return err
	}
	sl.apps, sl.reviewIDs, sl.installs, sl.ratings, sl.loadedAt = apps, ids, installs, nil, now
	return nil
}

// cached reads the shared list. A missing key, an empty list and a value that is not a JSON
// list of objects are all a miss, as in Python.
func (s *Store) cached(ctx context.Context, key string) (records []map[string]any, hit bool, err error) {
	raw, present, err := s.redis.Get(ctx, key)
	if err != nil || !present {
		return nil, false, err
	}
	if key == publicCacheKey {
		var valid bool
		raw, valid = decodePublicCache(raw)
		if !valid {
			return nil, false, nil
		}
	}
	if !decodes(raw, &records) || len(records) == 0 {
		return nil, false, nil
	}
	for i, record := range records {
		records[i] = appscatalog.Redact(record)
	}
	return records, true, nil
}

// publish writes the reduced list to the shared cache in the form Python writes. A failed
// write is counted and the request goes on: the cache is an optimisation.
func (s *Store) publish(ctx context.Context, spec slotSpec, records []map[string]any) {
	portable := make([]any, len(records))
	for i, record := range records {
		portable[i] = pythonForm(record)
	}
	raw, err := json.Marshal(portable)
	if err == nil && spec.cacheKey == publicCacheKey {
		raw, err = encodePublicCache(raw)
	}
	if err != nil {
		s.cacheWriteFailures.Add(1)
		return
	}
	s.writeCache(ctx, spec.cacheKey, string(raw), spec.ttl)
}

func (s *Store) writeCache(ctx context.Context, key, value string, ttl time.Duration) {
	if err := s.redis.SetEX(ctx, key, value, ttl); err != nil {
		s.cacheWriteFailures.Add(1)
	}
}

// pythonForm rewrites a stored value for the shared cache: a timestamp becomes the text
// Python's json.dumps(default=str) writes for it.
func pythonForm(value any) any {
	switch v := value.(type) {
	case time.Time:
		text := v.UTC().Format("2006-01-02 15:04:05")
		if micros := v.Nanosecond() / int(time.Microsecond); micros != 0 {
			text += fmt.Sprintf(".%06d", micros)
		}
		return text + "+00:00"
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = pythonForm(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = pythonForm(item)
		}
		return out
	default:
		return value
	}
}

// build keeps the records the wire model accepts.
func build(records []map[string]any) []appscatalog.App {
	apps := make([]appscatalog.App, 0, len(records))
	for _, record := range records {
		if app, ok := appscatalog.BuildApp(record); ok {
			apps = append(apps, app)
		}
	}
	return apps
}

// ratings reads the review aggregate of every app.
func (s *Store) ratings(ctx context.Context, ids []string) (map[string]appscatalog.Rating, error) {
	reviews, err := s.reviews(ctx, ids)
	if err != nil {
		return nil, err
	}
	ratings := make(map[string]appscatalog.Rating, len(ids))
	for _, id := range ids {
		average, count := rules.Rating(reviews[id])
		ratings[id] = appscatalog.Rating{Average: average, Count: count}
	}
	return ratings, nil
}
