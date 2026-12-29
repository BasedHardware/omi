package usercontentstore

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const maxStatsBytes = 262144

type statsPayload struct {
	Version int                   `json:"schema_version"`
	Stats   map[string]statsEntry `json:"stats"`
}

type statsEntry struct {
	Count   *int        `json:"conversation_count"`
	Heard   *string     `json:"last_heard_at"`
	Seconds *apix.Float `json:"talk_seconds"`
	Auto    *int        `json:"auto_conversation_count"`
}

func (s *Store) statsKey(ctx context.Context, owner string) string {
	if s.cache == nil {
		return ""
	}
	genKey := "people_stats:v1:" + owner + ":generation"
	if _, err := s.cache.SetNX(ctx, genKey, s.newID(), 24*time.Hour); err != nil {
		return ""
	}
	gen, ok, err := s.cache.Get(ctx, genKey)
	if err != nil || !ok || gen == "" {
		return ""
	}
	return "cache:" + base64.StdEncoding.EncodeToString([]byte("users/"+owner+"/people_stats/v1/"+gen+"/1000"))
}

// A malformed or unavailable cache falls through to the fenced scan.
func (s *Store) peopleStats(ctx context.Context, owner string) (string, map[string]*personStats) {
	key := s.statsKey(ctx, owner)
	if key == "" {
		return "", nil
	}
	raw, ok, err := s.cache.Get(ctx, key)
	if err != nil || !ok || len(raw) > maxStatsBytes {
		return key, nil
	}
	var data statsPayload
	if json.Unmarshal([]byte(raw), &data) != nil || data.Version != 1 || data.Stats == nil {
		return key, nil
	}
	stats := map[string]*personStats{}
	for id, v := range data.Stats {
		if v.Count == nil || v.Auto == nil || v.Seconds == nil || *v.Auto < 0 || *v.Auto > *v.Count || *v.Seconds < 0 {
			return key, nil
		}
		entry := &personStats{conversations: *v.Count, automatic: *v.Auto, seconds: float64(*v.Seconds)}
		if v.Heard != nil {
			stamp, valid := RecapTime(*v.Heard)
			if !valid {
				return key, nil
			}
			entry.heard = stamp
		}
		stats[id] = entry
	}
	return key, stats
}

func (s *Store) saveStats(ctx context.Context, owner, key string, stats map[string]*personStats) {
	if key != s.statsKey(ctx, owner) {
		return
	}
	payload := statsPayload{Version: 1, Stats: map[string]statsEntry{}}
	for id, item := range stats {
		seconds := apix.Float(item.seconds)
		v := statsEntry{Count: &item.conversations, Seconds: &seconds, Auto: &item.automatic}
		if !item.heard.IsZero() {
			layout := "2006-01-02T15:04:05-07:00"
			if item.heard.Nanosecond() != 0 {
				layout = "2006-01-02T15:04:05.000000-07:00"
			}
			stamp := item.heard.Format(layout)
			v.Heard = &stamp
		}
		payload.Stats[id] = v
	}
	// Match the separators used by Python's json.dumps.
	data, err := json.MarshalIndent(payload, "", "")
	if err != nil {
		return
	}
	raw := strings.NewReplacer(",\n", ", ", "\n", "").Replace(string(data))
	if len(raw) <= maxStatsBytes {
		if err = s.cache.SetEX(ctx, key, raw, time.Minute); err != nil {
			return
		}
	}
}
