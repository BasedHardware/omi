package usercontentstore

import (
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type personStats struct {
	conversations, automatic int
	heard                    time.Time
	seconds                  float64
}

func attachStats(tx docstore.TenantReadTx, people []record) error {
	if len(people) == 0 {
		return nil
	}
	stats := map[string]*personStats{}
	for _, person := range people {
		if id, ok := person["id"].(string); ok {
			stats[id] = &personStats{}
		}
	}
	scan := docstore.GroupScan{
		Collection: "conversations", Limit: 100, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
		Fields: strings.Fields("discarded is_locked pre_pairing_quarantined home_hidden_reason started_at created_at transcript_segments"),
	}
	for range 10 {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		for _, row := range rows {
			accumulateStats(row.Fields, stats)
		}
		if len(rows) < scan.Limit {
			break
		}
		tail := rows[len(rows)-1]
		scan.AfterPath, scan.After = tail.Path, []any{tail.Fields["created_at"]}
	}
	for _, person := range people {
		id, ok := person["id"].(string)
		if !ok {
			continue
		}
		entry := stats[id]
		person["conversation_count"] = entry.conversations
		person["auto_conversation_count"] = entry.automatic
		person["talk_seconds"] = entry.seconds
		if !entry.heard.IsZero() {
			person["last_heard_at"] = entry.heard
		}
	}
	return nil
}

func accumulateStats(conversation record, stats map[string]*personStats) {
	if conversation["is_locked"] == true || conversation["discarded"] == true || playback.Quarantined(conversation) {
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
		if !ok || stats[id] == nil {
			continue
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
