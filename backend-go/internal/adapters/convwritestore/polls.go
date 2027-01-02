package convwritestore

import (
	"context"
	"encoding/json"
	"maps"
	"path"
	"regexp"
	"slices"
	"strconv"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Polls shares the marker refresh timestamps across requests on one replica.
type Polls struct {
	ownerEmail             func(context.Context, string) string
	index                  *indexClient
	SkipDirty              bool
	Repeats                bool
	ReadEdit               func(docstore.TenantReadTx, string, convwrite.Edit, bool) (time.Time, row, error)
	Render                 func(row, time.Time, bool) (json.RawMessage, error)
	StageEdit              func(*docstore.Tx, string, string, row, time.Time) error
	Allowed                func(docstore.TenantReadTx, string, row) (bool, error)
	RefusePaidLock         func()
	SubscriptionLaunch     time.Time
	LegacyUnlaunched       func(string) bool // Only Python replay supplies the pre-launch policy.
	SupportCredit          bool
	usage                  usageSettings
	Hidden                 func(docstore.TenantReadTx, convwrite.Edit, string, row, time.Time) bool
	History                func(context.Context, apix.Call) (string, bool)
	Reviewers              map[string]bool
	Docs                   *docstore.Store
	Redis                  *redisx.Client
	Clock                  clock.Clock
	Admission              func(context.Context, docstore.TenantReadTx, string, time.Time, bool, bool, bool) (bool, bool)
	OpenGist               func(string, string) ([]byte, error)
	Prepare                func(docstore.TenantReadTx, string, time.Time, map[string]any) (map[string]any, error)
	Experiment             func(context.Context, apix.Call, string) bool
	mu                     sync.Mutex
	refreshed, betaRefresh map[string]time.Time
	betaSeen               map[string]time.Time
}

const (
	betaPrefix    = "episodes:client_seen:"
	capablePrefix = "conversations_v3:client_capable:"
	markerTTL     = 14 * 24 * 60 * 60
)

const markerLimit = 50_000

func (s *Polls) note(ctx context.Context, key string, now time.Time, beta bool) bool {
	s.mu.Lock()
	cache := &s.refreshed
	if beta {
		cache = &s.betaRefresh
	}
	if last, ok := (*cache)[key]; ok && now.Sub(last) < time.Hour {
		s.mu.Unlock()
		return true
	}
	// Beta claims before the TTL lookup. Capability requires a successful write first.
	if beta {
		rememberMarker(cache, key, now, true)
	}
	s.mu.Unlock()
	if beta {
		if ttl, err := s.Redis.Do(ctx, "TTL", key); err == nil && ttl.Int > markerTTL-3600 {
			return true
		}
	}
	_, err := s.Redis.Do(ctx, "SET", key, "1", "EX", strconv.Itoa(markerTTL))
	s.mu.Lock()
	defer s.mu.Unlock()
	if err != nil && beta {
		delete(*cache, key)
	}
	if err == nil && !beta {
		rememberMarker(cache, key, now, false)
	}
	return err == nil
}

func rememberMarker(cache *map[string]time.Time, key string, now time.Time, prune bool) {
	if *cache == nil {
		*cache = make(map[string]time.Time)
	}
	m := *cache
	m[key] = now
	if prune && len(m) > markerLimit {
		maps.DeleteFunc(m, func(_ string, last time.Time) bool { return now.Sub(last) >= time.Hour })
	}
	if len(m) > markerLimit {
		clear(m)
		m[key] = now
	}
}

func (s *Polls) noteBeta(ctx context.Context, c docstore.Live, beta bool) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	now := s.Clock.Now()
	if beta {
		s.mu.Lock()
		rememberMarker(&s.betaSeen, c.Tenant(), now, false)
		s.mu.Unlock()
		s.note(ctx, betaPrefix+c.Tenant(), now, true)
	}
	s.mu.Lock()
	seen, ok := s.betaSeen[c.Tenant()]
	s.mu.Unlock()
	return beta || ok && now.Sub(seen) < 120*time.Second, nil
}

// backend/database/early_name_budget.py owns these numbers and spends from the same counter.
const (
	previewPrefix = "rl:early-name:v1:polls:"
	previewUSD    = "0.000004"
	previewsUSD   = "1.0"
	previewTake   = `
local key = ARGV[1] .. math.floor(tonumber(redis.call('TIME')[1]) / 86400)
local spent = tonumber(redis.call('GET', key)) or 0
if spent + tonumber(ARGV[2]) > tonumber(ARGV[3]) then return false end
redis.call('INCRBYFLOAT', key, ARGV[2])
redis.call('EXPIRE', key, 172800)
return key
`
)

// allowPreview pays for one Mac or web poll. Without an answer the caller keeps its ordinary list.
func (s *Polls) allowPreview(ctx context.Context) bool {
	return s.Redis != nil && takePreview(ctx, s.Redis, previewPrefix, previewUSD) != ""
}

// takePreview returns the day's counter, or nothing when the spend would pass the limit.
func takePreview(ctx context.Context, redis *redisx.Client, prefix, usd string) string {
	day, err := redis.Do(ctx, "EVAL", previewTake, "0", prefix, usd, previewsUSD)
	if err != nil || day.Nil {
		return ""
	}
	return day.Str
}

// Live checks the holdout only when a complete scan found no active window.
func (s *Polls) Live(ctx context.Context, c apix.Call, beta, refresh bool) (bool, map[string]any, error) {
	uid, now := c.Tenant(), s.Clock.Now()
	var err error
	capable := false
	if !refresh && !s.allowPreview(ctx) {
		return false, nil, nil
	}
	if refresh {
		beta, err = s.noteBeta(ctx, c, beta)
		if err != nil {
			return false, nil, err
		}
		capable = s.note(ctx, capablePrefix+uid, now, false)
	}
	var enabled bool
	var card map[string]any
	err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		enabled, _ = s.Admission(ctx, tx, uid, now, beta, capable, false)
		card = nil
		if !enabled {
			return nil
		}
		var windowErr error
		var complete bool
		card, complete, windowErr = s.window(tx, uid, now)
		if windowErr == nil && card == nil && complete {
			_, held := s.Admission(ctx, tx, uid, now, beta, capable, true)
			enabled = !held
		}
		return windowErr
	})
	if err == nil && card != nil && !s.showDevice(ctx, c, card) {
		delete(card, "v3_capture_device_id")
	}
	return enabled, card, err
}

func (s *Polls) showDevice(ctx context.Context, c apix.Call, card map[string]any) bool {
	device, ok := card["v3_capture_device_id"].(string)
	if !ok || card["is_locked"] == true || s.Experiment == nil {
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

func (s *Polls) window(tx docstore.TenantReadTx, uid string, now time.Time) (map[string]any, bool, error) {
	recent := now.Add(-10 * time.Minute)
	left := 200
	for _, start := range []time.Time{recent, now.Add(-2 * time.Hour)} {
		q := docstore.Stream{Collection: "conversations", Limit: left, Orders: []docstore.ScanOrder{{Field: "finished_at"}},
			Fields: []string{"id", "structured", "user_title", "data_protection_level", "started_at", "created_at", "finished_at", "status", "tile_state", "v3_derived", "recording", "home_hidden", "deleted", "discarded", "is_locked", "v3_recording_ids", "v3_capture_device_id",
				"v3_live_title_state", "v3_early_name", "sync_content_revision", "title_locked", "manual_end", "imported", "is_deleted", "v3_owner_deleted", "backfilled", "hidden", "sync_merged_into", "processing_tier", "home_content_invalidated", "pre_pairing_quarantined", "home_hidden_reason", "v3_audio_erased", "v3_recording_text_erased", "v3_text_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans", "v3_silent_recovery"},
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
			card, err := s.Prepare(tx, uid, now, snap.Fields)
			if err != nil {
				return false, err
			}
			at, ok := card["finished_at"].(time.Time)
			if ok && at.After(latest) && active(card) {
				card["is_locked"] = truthy(card["is_locked"])
				best, latest = card, at
			}
			return false, nil
		})
		if err != nil || best != nil || left == 0 {
			s.attachOverview(tx, uid, best)
			return best, best != nil || left > 0, err
		}
	}
	return nil, true, nil
}

func (s *Polls) attachOverview(tx docstore.TenantReadTx, uid string, card map[string]any) {
	if gist := s.overview(uid, card); gist != "" && sourcesCurrent(tx, card) {
		card["early_overview"] = gist
	}
}

// Speech may already be stored while the builder still owes the updated card.
func sourcesCurrent(tx docstore.TenantReadTx, card map[string]any) bool {
	raw, hasIDs := card["v3_recording_ids"].([]any)
	state, hasState := card["v3_early_name"].(map[string]any)
	planned, hasPlan := state["sources"].([]any)
	if !hasIDs || !hasState || !hasPlan || len(raw) != len(planned) {
		return false
	}
	ids := make([]string, len(raw))
	for i, value := range raw {
		id, ok := value.(string)
		if !ok {
			return false
		}
		ids[i] = id
	}
	blocked := []string{"deleted", "is_deleted", "v3_owner_deleted", "discarded", "is_locked", "backfilled", "imported", "sync_merged_into", "home_hidden", "hidden", "home_content_invalidated", "v3_audio_erased", "v3_recording_text_erased", "v3_text_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans", "v3_silent_recovery", "pre_pairing_quarantined", "v3_manual_end", "v3_manual_end_requested"}
	fields := slices.Concat(blocked, []string{"sync_content_revision", "v3_speech_landed_at", "processing_tier", "data_protection_level", "home_hidden_reason"})
	rows, err := tx.GetMasked("conversations", ids, fields)
	if err != nil || len(rows) != len(ids) {
		return false
	}
	for i, row := range rows {
		before, ok := planned[i].(map[string]any)
		data := row.Fields
		if !ok || !row.Exists || before["sync_content_revision"] != data["sync_content_revision"] ||
			before["v3_speech_landed_at"] != data["v3_speech_landed_at"] || data["processing_tier"] == "historical" ||
			data["data_protection_level"] == "private" || data["data_protection_level"] == "e2ee" ||
			data["home_hidden_reason"] == "pre_account_untrusted_capture" {
			return false
		}
		for _, field := range blocked {
			if truthy(data[field]) {
				return false
			}
		}
	}
	return true
}

func (s *Polls) overview(uid string, card map[string]any) string {
	state, hasState := card["v3_early_name"].(map[string]any)
	revision, hasRevision := card["sync_content_revision"].(int64)
	ciphertext, sealed := state["ciphertext"].(string)
	if !hasState || !hasRevision || !sealed || !active(card) || card["v3_derived"] != true || card["v3_live_title_state"] != "published" ||
		revision < 1 || state["covered"] != revision || ciphertext == "" || s.OpenGist == nil ||
		card["processing_tier"] == "historical" || card["data_protection_level"] == "private" ||
		card["data_protection_level"] == "e2ee" || card["home_hidden_reason"] == "pre_account_untrusted_capture" {
		return ""
	}
	for _, k := range []string{"is_locked", "title_locked", "user_title", "manual_end", "imported", "is_deleted", "v3_owner_deleted", "backfilled", "hidden", "sync_merged_into", "home_content_invalidated", "pre_pairing_quarantined", "v3_audio_erased", "v3_recording_text_erased", "v3_text_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans", "v3_silent_recovery"} {
		if truthy(card[k]) {
			return ""
		}
	}
	plain, err := s.OpenGist(uid, ciphertext)
	if err != nil || string(plain) == ciphertext {
		return ""
	}
	return string(plain)
}

func active(card map[string]any) bool {
	return card["status"] == "in_progress" && card["tile_state"] == "live" &&
		!truthy(card["recording"]) && !truthy(card["home_hidden"]) && !truthy(card["deleted"]) && !truthy(card["discarded"])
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
