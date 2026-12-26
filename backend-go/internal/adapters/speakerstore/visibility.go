package speakerstore

import (
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// These are the fields used by Python's default is_visible_conversation predicate.
// The recent binding scan also needs created_at to apply its date bounds.
const visibilityFields = "created_at started_at finished_at status deleted discarded recording dream_duplicate_of " +
	"sync_bridge_pending relevance_decision summary_blocked_reason record_lane_owner record_projection_revision " +
	"record_upload_failed record_audio_partial structured.title_provenance sync_relevance_user_kept has_photos photos " +
	"user_title starred folder_user_set pre_pairing_quarantined home_hidden_reason"

func (s *Store) visible(row fields, now time.Time) bool {
	if len(row) == 0 || row["status"] == "failed" || anyTruthy(row, "recording", "deleted", "discarded", "dream_duplicate_of") || playback.Quarantined(playback.Doc(row)) {
		return false
	}
	if anyTruthy(row, "sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set") {
		return true
	}
	expires := number(field[fields](row, "sync_bridge_pending")["expires_at"])
	if expires > float64(now.UnixMicro())/1e6 {
		return false
	}
	if row["status"] != "completed" {
		return true
	}
	decision := field[fields](row, "relevance_decision")
	discard := decision["verdict"] == "discard" && decision["decided_by"] == "rule" &&
		slices.Contains([]string{"no_content_words", "filler_only", "mic_check", "empty_transcript"}, field[string](decision, "reason"))
	return !discard && (!s.hideSettlingRows || !settling(row, decision, now))
}

func settling(row, decision fields, now time.Time) bool {
	if row["summary_blocked_reason"] == "content_below_floor" || decision["reason"] == "content_below_floor" {
		return true
	}
	if anyTruthy(row, "record_projection_revision", "record_upload_failed", "record_audio_partial") {
		return false
	}
	finished := field[time.Time](row, "finished_at")
	if finished.IsZero() || now.Sub(finished) >= 2*time.Hour {
		return false
	}
	title := field[string](field[fields](row, "structured"), "title_provenance")
	if title == "server_minimum" || title == "historical_minimum" {
		return true
	}
	started := field[time.Time](row, "started_at")
	owner := field[string](row, "record_lane_owner")
	return !started.IsZero() && (owner == "batch_live_v1" || owner == "batch_sync_v1") && finished.Sub(started) < time.Minute
}

func anyTruthy(row fields, keys ...string) bool {
	return slices.ContainsFunc(keys, func(key string) bool { return truthy(row[key]) })
}

func number(value any) float64 {
	switch v := value.(type) {
	case int64:
		return float64(v)
	case float64:
		return v
	default:
		return 0
	}
}
