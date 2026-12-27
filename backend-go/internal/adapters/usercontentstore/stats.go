package usercontentstore

import (
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type personStats struct {
	conversations, automatic int
	heard                    time.Time
	seconds                  float64
}

func (s *Store) attachStats(tx docstore.TenantReadTx, owner string, people []record, stats map[string]*personStats) error {
	if len(people) == 0 {
		return nil
	}
	scan := docstore.GroupScan{
		Collection: "conversations", Limit: 100, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
		Filters: []docstore.Filter{{Field: "discarded", Operator: "==", Value: false}},
		Fields:  strings.Fields("recording dream_duplicate_of deleted discarded is_locked pre_pairing_quarantined home_hidden_reason started_at created_at transcript_segments transcript_segments_compressed data_protection_level"),
	}
	remaining := 1000
	for remaining > 0 {
		scan.Limit = min(100, remaining)
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		for _, row := range rows {
			if pyvalue.Truthy(row.Fields["recording"]) || pyvalue.Truthy(row.Fields["dream_duplicate_of"]) || pyvalue.Truthy(row.Fields["deleted"]) || playback.Quarantined(row.Fields) {
				continue
			}
			remaining--
			if s.StatsTranscript != nil {
				row.Fields["transcript_segments"] = s.StatsTranscript(owner, row.Fields)
			}
			accumulateStats(row.Fields, stats)
		}
		if len(rows) < scan.Limit {
			break
		}
		tail := rows[len(rows)-1]
		scan.AfterPath, scan.After = tail.Path, []any{tail.Fields["created_at"]}
	}
	applyStats(people, stats)
	return nil
}

func applyStats(people []record, stats map[string]*personStats) {
	for _, person := range people {
		id, ok := person["id"].(string)
		if !ok {
			continue
		}
		entry := stats[id]
		if entry == nil {
			entry = &personStats{}
		}
		statsReasons(person, entry)
		person["conversation_count"] = entry.conversations
		person["auto_conversation_count"] = entry.automatic
		person["talk_seconds"] = apix.Float(entry.seconds)
		person["last_heard_at"] = nil
		if !entry.heard.IsZero() {
			person["last_heard_at"] = entry.heard
		}
	}
}

func statsReasons(person record, stats *personStats) {
	reasons, ok := person["confidence_reasons"].([]any)
	if !ok {
		person["confidence"] = "unknown"
		person["confidence_reasons"] = []any{}
		person["labels_to_confirm"] = nil
		return
	}
	for i, reason := range reasons {
		r, valid := reason.(record)
		if !valid || r["code"] != "voice_ready" && r["code"] != "needs_voice" {
			continue
		}
		if stats.automatic > 0 {
			person["confidence_reasons"] = slices.Insert(reasons, i+1, any(record{"code": "auto_unconfirmed", "count": stats.automatic}))
		} else if stats.conversations == 0 {
			person["confidence_reasons"] = slices.Insert(reasons, i+1, any(record{"code": "not_heard", "count": 1}))
		}
		break
	}
}

func accumulateStats(conversation record, stats map[string]*personStats) {
	if pyvalue.Truthy(conversation["is_locked"]) || pyvalue.Truthy(conversation["discarded"]) {
		return
	}
	segments, ok := conversation["transcript_segments"].([]any)
	if !ok {
		return
	}
	heard := heardAt(conversation)
	seen := map[string]bool{}
	for _, raw := range segments {
		segment, ok := raw.(record)
		if !ok {
			continue
		}
		id, ok := segment["person_id"].(string)
		if !ok || id == "" {
			continue
		}
		if stats[id] == nil {
			stats[id] = &personStats{}
		}
		entry := stats[id]
		source, auto := segment["speaker_match_source"].(string)
		auto = auto && source != ""
		if previous, found := seen[id]; found {
			auto = auto && previous
		}
		seen[id] = auto
		entry.seconds += segmentDuration(segment)
	}
	for id, auto := range seen {
		entry := stats[id]
		entry.conversations++
		if auto {
			entry.automatic++
		}
		if heard.After(entry.heard) {
			entry.heard = heard
		}
	}
}

func heardAt(conversation record) time.Time {
	if started, ok := conversation["started_at"].(time.Time); ok {
		return started
	}
	if created, ok := conversation["created_at"].(time.Time); ok {
		return created
	}
	return time.Time{}
}

func segmentDuration(segment record) float64 {
	start, startOK := seconds(segment["start"])
	end, endOK := seconds(segment["end"])
	if startOK && endOK && end > start {
		return end - start
	}
	return 0
}

func seconds(value any) (float64, bool) {
	switch n := value.(type) {
	case int64:
		return float64(n), true
	case float64:
		return n, true
	default:
		return 0, false
	}
}
