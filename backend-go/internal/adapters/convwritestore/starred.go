package convwritestore

import (
	"strings"
	"time"
)

// projectStarred applies the default batch hold presentation to the wire copy only.
func projectStarred(out, m row, now time.Time) {
	if strings.TrimSpace(str(m["user_title"])) != "" {
		return
	}
	notes := obj(out["structured"])
	title := strings.Join(strings.Fields(strings.ToLower(str(notes["title"]))), " ")
	if suffix, ok := strings.CutPrefix(title, "discussion "); ok && (suffix == "notes" || strings.Trim(suffix, "0123456789") == "") && emptyNotes(notes) {
		title = ""
		notes["title"] = ""
	}
	batch := m["record_lane_owner"] == "batch_live_v1" || m["record_lane_owner"] == "batch_sync_v1"
	segments, ok := out["transcript_segments"].([]row)
	if !batch || !ok || len(segments) > 0 || title != "" || m["status"] != "completed" || number(m["record_projection_revision"]) > 0 {
		return
	}
	deadline := holdDeadline(m)
	if deadline.IsZero() {
		return
	}
	failed := m["record_upload_failed"] == true || m["finalization_status"] == "dead_letter"
	if !failed {
		out["summary_retryable"] = false
	}
	if !failed && now.Before(deadline) {
		out["status"] = "processing"
		notes["title"] = "Transcribing…"
		return
	}
	out["status"] = "completed"
	notes["title"] = "Couldn't transcribe"
	if !failed {
		out["transcription_wait"] = "overdue"
	}
}

func emptyNotes(notes row) bool {
	for _, k := range []string{"gist", "overview"} {
		if strings.TrimSpace(str(notes[k])) != "" {
			return false
		}
	}
	for _, item := range list(notes["sections"]) {
		if strings.TrimSpace(str(obj(item)["body_markdown"])) != "" {
			return false
		}
	}
	return len(list(notes["events"])) == 0 && len(list(notes["action_items"])) == 0
}

func holdDeadline(m row) time.Time {
	prefix := "home_transcription"
	if m[prefix+"_deadline_at"] == nil {
		prefix = "episode_transcription"
	}
	deadline := stamp(m[prefix+"_deadline_at"])
	if deadline.IsZero() {
		return time.Time{}
	}
	start := stamp(m[prefix+"_pending_at"])
	if start.IsZero() {
		start = deadline.Add(-2 * time.Hour)
	}
	for _, k := range []string{"record_admitted_at", "home_transcription_queue_observed_at"} {
		if n := number(m[k]); n > 0 && n < 253402300800 {
			if admitted := time.Unix(int64(n), 0); admitted.After(start) {
				start = admitted
			}
		}
	}
	return start.Add(24 * time.Hour)
}
