// Package convwritestore reads projected live windows and refreshes client markers.
package convwritestore

import (
	"context"
	"path"
	"regexp"
	"strconv"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store shares refresh timestamps across polls on this replica.
type Store struct {
	Docs           *docstore.Store
	Redis          *redisx.Client
	Clock          clock.Clock
	Admission      func(context.Context, docstore.TenantReadTx, string, time.Time, bool, bool, bool) (bool, bool)
	Prepare        func(docstore.TenantReadTx, string, time.Time, map[string]any) (map[string]any, error)
	ObserveEpisode func(string, string, string, bool)
	Experiment     func(context.Context, apix.Call, string) bool
	mu             sync.Mutex
	refreshed      map[string]time.Time
	betaSeen       map[string]time.Time
}

const (
	betaPrefix    = "episodes:client_seen:"
	capablePrefix = "conversations_v3:client_capable:"
	markerTTL     = 14 * 24 * 60 * 60
)

func (s *Store) note(ctx context.Context, key string, now time.Time, beta bool) bool {
	s.mu.Lock()
	last, ok := s.refreshed[key]
	s.mu.Unlock()
	if ok && now.Sub(last) < time.Hour {
		return true
	}
	fresh := false
	if beta {
		ttl, err := s.Redis.Do(ctx, "TTL", key)
		fresh = err == nil && ttl.Int > markerTTL-3600
	}
	if !fresh {
		if _, err := s.Redis.Do(ctx, "SET", key, "1", "EX", strconv.Itoa(markerTTL)); err != nil {
			return false
		}
	}
	s.mu.Lock()
	if len(s.refreshed) >= 100000 || s.refreshed == nil {
		s.refreshed = make(map[string]time.Time)
	}
	s.refreshed[key] = now
	s.mu.Unlock()
	return true
}

// Episode records migration progress even on a retired endpoint with invalid query parameters.
func (s *Store) Episode(ctx context.Context, c apix.Call, pattern, channel, build string) error {
	beta, err := s.noteBeta(ctx, c, channel == "beta")
	if err != nil {
		return err
	}
	uid := c.Tenant()
	var enabled bool
	err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		enabled, _ = s.Admission(ctx, tx, uid, s.Clock.Now(), beta, false, false)
		return nil
	})
	if err == nil && s.ObserveEpisode != nil {
		s.ObserveEpisode(pattern, channel, build, enabled)
	}
	return err
}

func (s *Store) noteBeta(ctx context.Context, c apix.Call, beta bool) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	now := s.Clock.Now()
	if beta {
		s.mu.Lock()
		if s.betaSeen == nil || len(s.betaSeen) >= 50000 {
			s.betaSeen = make(map[string]time.Time)
		}
		s.betaSeen[c.Tenant()] = now
		s.mu.Unlock()
		s.note(ctx, betaPrefix+c.Tenant(), now, true)
	}
	s.mu.Lock()
	seen, ok := s.betaSeen[c.Tenant()]
	s.mu.Unlock()
	return beta || ok && now.Sub(seen) < 120*time.Second, nil
}

// Live checks the holdout only when a complete scan found no active window.
func (s *Store) Live(ctx context.Context, c apix.Call, beta bool) (bool, map[string]any, error) {
	beta, err := s.noteBeta(ctx, c, beta)
	if err != nil {
		return false, nil, err
	}
	uid, now := c.Tenant(), s.Clock.Now()
	capable := s.note(ctx, capablePrefix+uid, now, false)
	var enabled bool
	var row map[string]any
	err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		enabled, _ = s.Admission(ctx, tx, uid, now, beta, capable, false)
		row = nil
		if !enabled {
			return nil
		}
		var windowErr error
		var complete bool
		row, complete, windowErr = s.window(tx, uid, now)
		if windowErr == nil && row == nil && complete {
			_, held := s.Admission(ctx, tx, uid, now, beta, capable, true)
			enabled = !held
		}
		return windowErr
	})
	if err == nil && row != nil && !s.showDevice(ctx, c, row) {
		delete(row, "v3_capture_device_id")
	}
	return enabled, row, err
}

func (s *Store) showDevice(ctx context.Context, c apix.Call, row map[string]any) bool {
	device, ok := row["v3_capture_device_id"].(string)
	if !ok || row["is_locked"] == true || s.Experiment == nil {
		return false
	}
	valid, err := regexp.MatchString("^(android|ios|linux|macos|web|windows)_[0-9a-f]{8}$", device)
	if err != nil || !valid {
		return false
	}
	for _, name := range []string{"end_button_by_device", "instant_live_text", "vendor_recognizer_on_opened_app"} {
		if s.Experiment(ctx, c, name) {
			return true
		}
	}
	return false
}

func (s *Store) window(tx docstore.TenantReadTx, uid string, now time.Time) (map[string]any, bool, error) {
	recent := now.Add(-10 * time.Minute)
	left := 200
	for _, start := range []time.Time{recent, now.Add(-2 * time.Hour)} {
		q := docstore.Stream{Collection: "conversations", Limit: left, Orders: []docstore.ScanOrder{{Field: "finished_at"}},
			Fields: []string{"id", "structured", "user_title", "data_protection_level", "started_at", "created_at", "finished_at", "status", "tile_state", "v3_derived", "recording", "home_hidden", "deleted", "discarded", "is_locked", "v3_recording_ids", "v3_capture_device_id"},
			Filters: []docstore.Filter{
				{Field: "v3_derived", Operator: "==", Value: true},
				{Field: "finished_at", Operator: ">=", Value: start},
				{Field: "started_at", Operator: "<=", Value: now.Add(5 * time.Minute)},
			}}
		if start.Before(recent) {
			q.Filters = append(q.Filters, docstore.Filter{Field: "finished_at", Operator: "<", Value: recent})
		}
		var best map[string]any
		var latest time.Time
		err := tx.StreamChildren(q, func(snap docstore.ScanRow) (bool, error) {
			left--
			snap.Fields["id"] = path.Base(snap.Path)
			row, err := s.Prepare(tx, uid, now, snap.Fields)
			if err != nil {
				return false, err
			}
			at, ok := row["finished_at"].(time.Time)
			if ok && at.After(latest) && active(row) {
				row["is_locked"] = truthy(row["is_locked"])
				best, latest = row, at
			}
			return false, nil
		})
		if err != nil || best != nil || left == 0 {
			return best, best != nil || left > 0, err
		}
	}
	return nil, true, nil
}

func active(row map[string]any) bool {
	return row["status"] == "in_progress" && row["tile_state"] == "live" &&
		!truthy(row["recording"]) && !truthy(row["home_hidden"]) && !truthy(row["deleted"]) && !truthy(row["discarded"])
}

func truthy(raw any) bool {
	switch v := raw.(type) {
	case nil:
		return false
	case bool:
		return v
	case int64:
		return v != 0
	case float64:
		return v != 0
	case string:
		return v != ""
	case []any:
		return len(v) > 0
	case map[string]any:
		return len(v) > 0
	case []byte:
		return len(v) > 0
	default:
		return true
	}
}
