package usercontentstore

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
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

func (s *Store) attachStats(ctx context.Context, tx docstore.TenantReadTx, owner string, people []record, stats map[string]*personStats, deadline time.Time) (bool, error) {
	if len(people) == 0 {
		return false, nil
	}
	if s.PrepareSpeech == nil {
		return false, usercontent.ErrUnavailable
	}
	partial, err := s.scanStats(ctx, tx, owner, stats, deadline)
	if err == nil {
		applyStats(people, stats)
	}
	return partial, err
}

// The visibility cap and the raw read budget are independent. Multipart
// reads consume the same budget as documents discarded by visibility.
func (s *Store) scanStats(ctx context.Context, tx docstore.TenantReadTx, owner string, stats map[string]*personStats, deadline time.Time) (bool, error) {
	scan := docstore.GroupScan{
		Collection: "conversations", Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
		Filters: []docstore.Filter{{Field: "discarded", Operator: "==", Value: false}},
		Fields:  strings.Fields("id recording dream_duplicate_of deleted discarded is_locked pre_pairing_quarantined home_hidden_reason started_at created_at transcript_segments transcript_segments_compressed data_protection_level manual_speaker_assignments manual_speaker_assignments_compressed"),
	}
	remaining, budget := 1000, 2000
	for remaining > 0 && budget > 0 && s.clock.Now().Before(deadline) {
		scan.Limit = min(100, remaining, budget)
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return false, err
		}
		budget -= len(rows)
		for _, row := range rows {
			if hiddenStats(row.Fields) {
				continue
			}
			if err = s.prepareStats(ctx, tx, owner, row, &budget, deadline); err != nil {
				if errors.Is(err, context.DeadlineExceeded) {
					return true, nil
				}
				return false, err
			}
			remaining--
			accumulateStats(row.Fields, stats)
		}
		if len(rows) < scan.Limit {
			return false, nil
		}
		tail := rows[len(rows)-1]
		scan.AfterPath, scan.After = tail.Path, []any{tail.Fields["created_at"]}
	}
	return remaining > 0, nil
}

func (s *Store) prepareStats(ctx context.Context, tx docstore.TenantReadTx, owner string, row docstore.ScanRow, budget *int, deadline time.Time) error {
	if !s.clock.Now().Before(deadline) {
		return context.DeadlineExceeded
	}
	if err := s.PrepareSpeech(ctx, tx, owner, documentID(row.Path), row.Fields, budget, true); err != nil {
		return err
	}
	if !s.clock.Now().Before(deadline) {
		return context.DeadlineExceeded
	}
	return nil
}

func hiddenStats(row record) bool {
	return pyvalue.Truthy(row["recording"]) || pyvalue.Truthy(row["dream_duplicate_of"]) || pyvalue.Truthy(row["deleted"]) || playback.Quarantined(row)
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
			person["last_heard_at"] = pyvalue.DateTime(entry.heard)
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
		auto := pyvalue.Truthy(segment["speaker_match_source"])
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
