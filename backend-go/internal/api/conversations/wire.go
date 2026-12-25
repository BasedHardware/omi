package conversations

import (
	"maps"
	"math"
	"time"
)

// Render projects the supported detail fields and their wire defaults.
func Render(row Detail) map[string]any {
	body := make(map[string]any)
	for _, key := range []string{
		"app_id", "audio_timeline", "backfilled", "calendar_event", "calendar_event_id", "call_id", "call_platform",
		"capture_coverage", "capture_group", "capture_time_trust", "capture_timezone", "client_device_id",
		"client_platform", "client_processing", "content_kind", "conversation_audio", "episode_id",
		"excluded_speakers", "external_data", "geolocation", "geolocation_scope", "home_hidden", "home_hidden_reason",
		"is_call", "kind", "language", "manual_end", "meeting_dedup_speech_s", "meeting_duration_s",
		"meeting_treatment_reason", "other_participants_location", "outline_kind", "processing_conversation_id",
		"processing_memory_id", "processing_state", "record_audio_partial", "recording", "recording_pieces",
		"speaker_resolution", "summary_covers_through", "summary_retryable", "sync_content_revision",
		"sync_relevance", "tile_state", "title_locked", "user_overview", "v3_derived", "v3_manual_cut_at",
		"v3_process_pending", "v3_recording_ids", "v3_rewrites", "v3_title_repeats",
	} {
		body[key] = nil
	}
	for _, key := range []string{"apps_results", "audio_files", "photos", "plugins_results", "suggested_summarization_apps", "user_corrections"} {
		body[key] = []any{}
	}
	for _, key := range []string{"deferred", "imported", "meeting_treatment_eligible", "private_cloud_sync_enabled", "uses_custom_stt"} {
		body[key] = false
	}
	maps.Copy(body, row.Stored)
	body["id"] = row.ID
	body["created_at"], body["updated_at"], body["arrival_at"] = wireTime(row.CreatedAt), nil, wireTime(row.CreatedAt)
	if !row.UpdatedAt.IsZero() {
		body["updated_at"] = wireTime(row.UpdatedAt)
	}
	body["started_at"], body["finished_at"] = wireTimePtr(row.StartedAt), wireTimePtr(row.FinishedAt)
	body["recorded_start"], body["recorded_end"] = recordedSpan(row)
	body["clock"], body["screenshot_sharing_enabled"] = "legacy", true
	body["folder_id"], body["discarded"], body["starred"], body["is_locked"] = row.FolderID, row.Discarded, row.Starred, row.Locked
	if row.StoredTiming != nil {
		body["arrival_at"], body["recorded_start"], body["recorded_end"], body["clock"] =
			wireTimePtr(row.StoredTiming.Arrival), wireTimePtr(row.StoredTiming.Start), wireTimePtr(row.StoredTiming.End), row.StoredTiming.Clock
	}
	body["language"] = row.Language
	body["recording"], body["home_hidden"], body["v3_derived"] = row.Recording, row.HomeHidden, row.Derived
	if len(row.Photos) != 0 {
		body["photos"] = row.Photos
	}
	if len(row.AppResults) != 0 {
		body["apps_results"] = row.AppResults
	}
	body["source"], body["status"], body["visibility"] = row.Source, row.Status, row.Visibility
	renderLifecycle(body, row)
	if row.Protection == "" {
		body["data_protection_level"] = nil
	} else {
		body["data_protection_level"] = row.Protection
	}
	if row.Locked {
		row.Events, row.ActionItems = nil, nil
	}
	note := map[string]any{
		"title": row.Title, "overview": row.Overview, "emoji": "💬", "category": "other",
		"events": noteArray(row.Events), "action_items": noteArray(row.ActionItems), "sections": noteArray(row.Sections),
	}
	if row.Emoji != nil {
		note["emoji"] = *row.Emoji
	}
	if row.Category != nil {
		note["category"] = *row.Category
	}
	body["structured"] = note
	body["transcript_segments"], body["transcript_segments_compressed"] = row.Segments, row.Compressed
	return body
}

func noteArray(items []any) []any {
	if items == nil {
		return []any{}
	}
	return items
}

func recordedSpan(row Detail) (any, any) {
	if row.StartedAt == nil {
		return nil, nil
	}
	start, end := *row.StartedAt, *row.StartedAt
	minOffset, maxOffset := math.Inf(1), 0.0
	for _, segment := range row.Segments {
		from, to := float64(segment.Start), float64(segment.End)
		if from < 0 || to < from || to >= float64(math.MaxInt64)/float64(time.Second) {
			continue
		}
		minOffset, maxOffset = min(minOffset, from), max(maxOffset, to)
	}
	switch {
	case !math.IsInf(minOffset, 1):
		start = start.Add(time.Duration(math.Round(minOffset*1e6)) * time.Microsecond)
		end = end.Add(time.Duration(math.Round(maxOffset*1e6)) * time.Microsecond)
	case len(row.Segments) == 0 && row.Status != "in_progress" && row.FinishedAt != nil:
		if row.FinishedAt.After(end) {
			end = *row.FinishedAt
		}
	}
	return wireTime(start), wireTime(end)
}

// wireTime is Pydantic's datetime: microseconds, six digits, or none when they are zero.
func wireTime(stamp time.Time) string {
	if stamp.Nanosecond()/1000 == 0 {
		return stamp.UTC().Format(time.RFC3339)
	}
	return stamp.UTC().Format("2006-01-02T15:04:05.000000Z")
}

func renderLifecycle(body map[string]any, row Detail) {
	if row.CaptureCoverage != "" {
		body["capture_coverage"] = row.CaptureCoverage
	}
	if row.ClientProcessing != nil && !row.Locked {
		body["client_processing"] = row.ClientProcessing
	}
	if row.SummaryRetryable != nil {
		body["summary_retryable"] = *row.SummaryRetryable
	}
	if row.Admission != "" {
		body["transcription_admission"] = string(row.Admission)
	}
	if row.Overdue {
		body["transcription_wait"] = "overdue"
	}
	if row.Transcribing || row.Overdue || row.Admission != "" {
		body["summary_retryable"] = false
	}
}

func wireTimePtr(stamp *time.Time) any {
	if stamp == nil {
		return nil
	}
	return wireTime(*stamp)
}
