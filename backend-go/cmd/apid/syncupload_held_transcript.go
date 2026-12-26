package main

import (
	"cmp"
	"encoding/json"
	"fmt"
	"maps"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (h *heldWrite) merge(row, user map[string]any) ([]map[string]any, error) {
	if _, offloaded := row["transcript_segments"].(map[string]any); offloaded {
		return nil, replayProblem("replay_not_persisted")
	}
	existing := storedcodec.Transcript(h.codec, h.uid, row, nil)
	if existing.Outcome != "ok" {
		return nil, replayProblem("replay_not_persisted")
	}
	seen := map[string]bool{}
	var merged []map[string]any
	add := func(seg map[string]any) {
		text := strings.ToLower(strings.Join(strings.Fields(pollValue[string](seg["text"])), " "))
		key := fmt.Sprintf("%.2f:%.2f:%s", heldFloat(seg["start"]), heldFloat(seg["end"]), text)
		if text != "" && !seen[key] {
			seen[key] = true
			merged = append(merged, seg)
		}
	}
	for _, raw := range existing.Segments {
		seg := pollValue[map[string]any](raw)
		if _, linked := seg["recurring_voice_id"]; linked {
			if user["save_other_voice_profiles"] != false && user["private_cloud_sync_enabled"] != false && pollTruthy(user["speaker_recurring_voices"]) {
				return nil, replayProblem("replay_not_persisted")
			}
			delete(seg, "recurring_voice_id")
		}
		add(seg)
	}
	for _, seg := range h.input.Segments {
		seg = maps.Clone(seg)
		if row == nil {
			seg["speaker_label_source"] = nil
			seg["speaker_match_source"] = nil
			seg["speaker_id_scope"] = nil
			seg["speech_profile_processed"] = true
			seg["speaker_identity_status"] = "unknown"
			if seg["is_user"] == true {
				seg["speaker_identity_status"] = "user"
			}
		}
		add(seg)
	}
	slices.SortStableFunc(merged, func(a, b map[string]any) int {
		return cmp.Or(cmp.Compare(heldFloat(a["start"]), heldFloat(b["start"])), cmp.Compare(heldFloat(a["end"]), heldFloat(b["end"])))
	})
	return merged, nil
}

func heldPrefix(text string, n int) string {
	r := []rune(text)
	return string(r[:min(len(r), n)])
}

func replayLabels(row map[string]any, segs []map[string]any) (string, string) {
	structured := pollValue[map[string]any](row["structured"])
	title := pollValue[string](structured["title"])
	overview := pollValue[string](structured["overview"])
	parts := make([]string, len(segs))
	for i, s := range segs {
		parts[i] = pollValue[string](s["text"])
	}
	if strings.TrimSpace(title) == "" {
		words := strings.Fields(strings.Join(parts, " "))
		title = strings.TrimSpace(heldPrefix(strings.Join(words[:min(len(words), 8)], " "), 100))
	}
	if strings.TrimSpace(overview) == "" {
		overview = heldPrefix(strings.Join(parts[:min(len(parts), 3)], " "), 300)
	}
	return title, overview
}

func (h *heldWrite) conversation(row, user map[string]any) (map[string]any, error) {
	segs, err := h.merge(row, user)
	if err != nil {
		return nil, err
	}
	h.receipt.Count = len(segs)
	level, err := replayLevel(row, user)
	if err != nil {
		return nil, err
	}
	blob, err := h.protect(segs, level)
	if err != nil {
		return nil, err
	}
	ids := slices.Clone(h.input.IDs)
	for _, v := range pollValue[[]any](row["local_replay_unit_ids"]) {
		if id, ok := v.(string); ok {
			ids = append(ids, id)
		}
	}
	slices.Sort(ids)
	p := map[string]any{"transcript_segments": blob, "transcript_segments_compressed": true, "data_protection_level": level,
		"local_replay_unit_ids": slices.Compact(ids), "discarded": false, "recording": false, "home_hidden": false, "home_hidden_reason": nil,
		"has_content": true, "summary_output_present": true, "home_list_visible": true}
	if !pollTruthy(row["language"]) {
		p["language"] = h.input.Language
	}
	start, end := h.bounds()
	if row == nil {
		if start.IsZero() {
			start = h.now
		}
		if end.IsZero() {
			end = start
		}
	}
	if old, ok := row["started_at"].(time.Time); ok {
		start = old
	} else if !start.IsZero() {
		p["started_at"] = start
	}
	if !end.IsZero() {
		p["finished_at"] = end
	} else {
		end = pollValue[time.Time](row["finished_at"])
	}
	replaySpan(p, row, segs, start, end, h.now)
	title, overview := replayLabels(row, segs)
	if row != nil {
		p["structured.title"] = title
		p["structured.overview"] = overview
		return p, nil
	}
	p["structured"] = map[string]any{"title": title, "overview": overview, "emoji": "💬", "category": "other", "action_items": []any{}, "events": []any{}, "sections": []any{}}
	enabled, set := user["private_cloud_sync_enabled"]
	p["private_cloud_sync_enabled"] = !set || enabled == true
	p["user_corrections"], err = h.codec.ProtectJSON(h.uid, []byte("[]"), level == "enhanced")
	if err != nil {
		return nil, err
	}
	h.creationFields(p, start)
	return p, h.home(p, segs, title, overview)
}

func replaySpan(p, row map[string]any, segs []map[string]any, start, finish, now time.Time) {
	p["arrival_at"] = now
	if row["arrival_at"] != nil {
		p["arrival_at"] = row["arrival_at"]
	}
	p["clock"] = replayClock(row)
	if start.IsZero() {
		p["recorded_start"] = nil
		p["recorded_end"] = nil
		return
	}
	var first, last time.Time
	for _, seg := range segs {
		a, b := heldFloat(seg["start"]), heldFloat(seg["end"])
		if b <= a || seg["audio_alignment"] == "unplaced" || seg["start"] == nil {
			continue
		}
		lo, hi := start.Add(time.Duration(a*1e6)*time.Microsecond), start.Add(time.Duration(b*1e6)*time.Microsecond)
		if first.IsZero() || lo.Before(first) {
			first = lo
		}
		if hi.After(last) {
			last = hi
		}
	}
	if first.IsZero() {
		first = start
	}
	if end, ok := row["sync_recorded_end_at"].(time.Time); ok {
		last = end
	} else if pollTruthy(row["sync_content_revision"]) && !pollTruthy(row["sync_live_target"]) {
		last = finish
	}
	if speech := pollValue[time.Time](row["last_speech_at"]); speech.After(last) {
		last = speech
	}
	if last.Before(first) {
		last = first
	}
	p["recorded_start"] = first
	p["recorded_end"] = last
}

func (h *heldWrite) creationFields(p map[string]any, start time.Time) {
	for k := range strings.FieldsSeq(`app_id audio_timeline backfilled calendar_event calendar_event_id call_id call_platform capture_coverage capture_group
 capture_time_trust capture_timezone client_device_id client_platform client_processing content_kind conversation_audio excluded_speakers external_data
 folder_id geolocation geolocation_scope is_call kind manual_end meeting_dedup_speech_s meeting_duration_s meeting_treatment_reason other_participants_location
 outline_kind processing_conversation_id processing_memory_id processing_state record_audio_partial recording_pieces speaker_resolution summary_blocked_reason
 summary_covers_through summary_due_at summary_retryable sync_content_revision sync_relevance tile_state title_locked user_overview v3_derived v3_manual_cut_at
 v3_process_pending v3_recording_ids v3_rewrites v3_title_repeats`) {
		p[k] = nil
	}
	for k := range strings.FieldsSeq("deferred has_photos home_content_invalidated home_has_tasks imported is_locked meeting_treatment_eligible starred summary_discard_receipted uses_custom_stt") {
		p[k] = false
	}
	for k := range strings.FieldsSeq("apps_results audio_files plugins_results recording_speaker_scopes suggested_summarization_apps") {
		p[k] = []any{}
	}
	if p["language"] == "" {
		p["language"] = "en"
	}
	p["id"] = h.receipt.ID
	p["client_session_id"] = h.input.Session
	p["created_at"] = start
	p["source"] = "omi"
	p["status"] = "completed"
	p["visibility"] = "private"
	p["screenshot_sharing_enabled"] = true
	p["recording_speaker_scopes_at_creation"] = true
	p["summary_processing_lease_until"] = 0
	p["summary_title_provenance"] = "generated"
	p["summary_completed_at"] = float64(h.now.UnixMicro()) / 1e6
	p["terminal_family_at"] = h.now
	p["user_corrections_compressed"] = true
	p["relevance_decision"] = map[string]any{"decided_by": "policy", "reason": "lifecycle_terminal_default", "rules_version": 5, "trigger": "lifecycle_terminal", "verdict": "keep"}
}

var heldWords = regexp.MustCompile(`[\x{3040}-\x{30ff}\x{3400}-\x{9fff}]|[\p{L}\p{N}]+`)

func heldVersion() string { return strings.ReplaceAll(uuid.NewString(), "-", "") }

func (h *heldWrite) home(p map[string]any, segs []map[string]any, title, overview string) error {
	p["home_projection_schema"] = 1
	p["home_started_at"] = p["started_at"]
	p["home_sort_at"] = p["started_at"]
	p["home_source_version"] = heldVersion()
	p["home_display_version"] = heldVersion()
	p["home_list_transcript_source_version"] = p["home_source_version"]
	var owner bool
	var end float64
	words := 0
	for _, seg := range segs {
		owner = owner || seg["is_user"] == true
		end = max(end, heldFloat(seg["end"]))
		words += len(heldWords.FindAllStringIndex(pollValue[string](seg["text"]), -1))
	}
	p["content_word_units"] = words
	for key, value := range map[string]map[string]any{
		"home_display":         {"schema": 1, "title": title, "emoji": "💬", "preview": overview, "summary_available": true, "notes_pending": false},
		"home_list_transcript": {"schema": 1, "has_owner_speech": owner, "preview_prefix": nil, "duration_seconds": max(0, int(end-heldFloat(segs[0]["start"])))},
	} {
		raw, err := json.Marshal(value)
		if err != nil {
			return err
		}
		p[key], err = h.codec.Seal(h.uid, raw)
		if err != nil {
			return err
		}
	}
	return nil
}

func (h *heldWrite) create(tx *docstore.Tx, p map[string]any) error {
	ref, err := docstore.Doc("users", h.uid, "conversations", h.receipt.ID)
	if err != nil {
		return err
	}
	if err = tx.Create(ref, p); err != nil {
		return err
	}
	for id, fields := range map[string]map[string]any{
		h.receipt.ID: {"home_dirty": true}, "home_feed_control": {"generation": heldVersion(), "ready": false},
	} {
		path, err := docstore.Doc("users", h.uid, "episode_links", id)
		if err != nil {
			return err
		}
		if err = tx.Merge(path, fields); err != nil {
			return err
		}
	}
	return nil
}

func replayLevel(row, user map[string]any) (string, error) {
	level := row["data_protection_level"]
	if level == nil {
		level = user["data_protection_level"]
		if level == nil {
			level = "enhanced"
		}
	}
	if level != "standard" && level != "enhanced" {
		return "", replayProblem("replay_not_persisted")
	}
	return pollValue[string](level), nil
}

func replayClock(row map[string]any) string {
	origin := pollValue[map[string]any](row["capture_evidence"])["origin"]
	source := cmp.Or(pollValue[string](row["clock"]), "imported")
	switch {
	case row["capture_time_trust"] == "untrusted":
		source = "imported"
	case pollTruthy(row["audio_timeline"]):
		source = "frame"
	case pollTruthy(row["sync_content_revision"]) || row["sync_recorded_end_at"] != nil:
		source = "device"
		if pollTruthy(row["sync_clock_run"]) {
			source = "estimated_device"
		}
	case origin == "live":
		source = "live_capture"
	}
	return source
}

func (h *heldWrite) protect(segs []map[string]any, level string) (any, error) {
	for _, seg := range segs {
		for _, key := range []string{"start", "end"} {
			if v, ok := seg[key].(float64); ok {
				seg[key] = apix.Float(v)
			}
		}
	}
	raw, err := json.Marshal(segs)
	if err != nil {
		return nil, err
	}
	return h.codec.ProtectJSON(h.uid, raw, level == "enhanced")
}
