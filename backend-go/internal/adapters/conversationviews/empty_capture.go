package conversationviews

import (
	"regexp"
	"strings"
	"time"
)

// Python backend/utils/summary_quality.py _PLACEHOLDER.
var placeholderTitle = regexp.MustCompile(`(?i)^(?:[-—–….*\s]+|(?:new|unknown) moment.*|untitled|none|null|in progress|processing[.…]*|transcribing[.…]*|writing notes[.…]*|conversation|talking|discussion notes|discussion \d+)$`)

// staleEmptyCapture is backend/utils/conversations/empty_capture.py applies(): an expired
// zero-content batch_live_v1 placeholder reads as noise. unsure reports a row that qualifies
// except for a title Python's fuller title check might still reject.
func staleEmptyCapture(fields map[string]any, row storedDetail, segments int, now time.Time) (noise, unsure bool) {
	if !emptyPlaceholder(fields, row, segments) {
		return false, false
	}
	for _, key := range []string{"home_transcription_deadline_at", "episode_transcription_deadline_at"} {
		if deadline, ok := fields[key].(time.Time); ok && deadline.After(now) {
			return false, false
		}
	}
	var anchor time.Time
	for _, key := range []string{"home_transcription_pending_at", "episode_transcription_pending_at"} {
		if pending, ok := fields[key].(time.Time); ok && pending.After(anchor) {
			anchor = pending
		}
	}
	if anchor.IsZero() {
		return false, false
	}
	bound := 2 * time.Hour // HOME_TRANSCRIPTION_DEADLINE_SECONDS
	if fields["server_batch_audio_received"] == true && fields["server_batch_audio_closed"] != true {
		bound = 24 * time.Hour // HOME_TRANSCRIPTION_MAX_AGE_SECONDS
	}
	if now.Sub(anchor) < bound {
		return false, false
	}
	if row.Structured != nil {
		title := strings.Join(strings.Fields(row.Structured.Title), " ")
		if title != "" && !placeholderTitle.MatchString(title) {
			return false, true
		}
	}
	return true, false
}

// emptyPlaceholder is applies()'s content and lifecycle test, before its clock.
func emptyPlaceholder(fields map[string]any, row storedDetail, segments int) bool {
	if fields["status"] != "in_progress" || fields["record_lane_owner"] != "batch_live_v1" || fields["has_content"] != false ||
		row.curated() || segments != 0 || row.Structured != nil && row.Structured.present() ||
		fields["summary_due_at"] != nil && !truthy(fields["summary_completed_at"]) && !truthy(fields["summary_output_present"]) ||
		fields["server_batch_audio_start"] != nil || fields["server_batch_audio_end"] != nil || fields["finalization_status"] == "dead_letter" {
		return false
	}
	for _, key := range []string{
		"record_projection_revision", "record_audio_partial", "record_upload_failed", "record_upload_sessions",
		"record_admitted_at", "home_transcription_queue_observed_at", "deleted", "discarded", "is_locked",
		"sync_merged_into", "summary_output_present", "summary_completed_at", "sync_content_revision",
	} {
		if truthy(fields[key]) {
			return false
		}
	}
	return true
}

// present is backend/utils/conversations/summary_delivery.py present().
func (note storedNote) present() bool {
	if strings.TrimSpace(note.Overview) != "" {
		return true
	}
	for _, item := range note.Sections {
		if section, ok := item.(map[string]any); ok {
			if body, ok := section["body_markdown"].(string); ok && strings.TrimSpace(body) != "" {
				return true
			}
		}
	}
	return false
}

// truthy is Python's bool() for a Firestore value.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	case []byte:
		return len(v) != 0
	}
	return true
}
