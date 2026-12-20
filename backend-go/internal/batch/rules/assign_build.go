package rules

import (
	"errors"
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"
)

// SplitAssignmentMedia implements projection_parts.py:54-119. Pass admitted
// speech spans and the frozen VAD cap. Publish parts in index order and resume
// from the first unreceipted part with a fresh assignment snapshot.
func SplitAssignmentMedia(media AssignmentMedia, maxVADSeconds float64, uuidv5 func(string) string) ([]AssignmentMedia, error) {
	if !assignFinite(maxVADSeconds) || maxVADSeconds <= 0 || uuidv5 == nil {
		return nil, errors.New("invalid assignment part configuration")
	}
	words, err := assignBoundedWords(media)
	if err != nil {
		return nil, err
	}
	spans := media.SpeechSpans
	if spans == nil {
		if media.RequiresAdmission {
			return nil, errors.New("assignment speech spans required")
		}
		spans = make([]AssignmentTurn, len(words))
		for i, word := range words {
			spans[i] = AssignmentTurn{Start: word.Start, End: word.End}
		}
	}
	if media.SpeechSpans != nil {
		spans, err = assignValidatedSpans(media)
		if err != nil {
			return nil, err
		}
	}
	groups, err := assignVADGroups(spans, maxVADSeconds)
	if err != nil {
		return nil, err
	}
	if len(groups) == 1 && media.SpeechSpans == nil {
		media.ConversationID = assignPartConversationID(media, 0, uuidv5)
		return []AssignmentMedia{media}, nil
	}
	buckets := make([][]AssignmentWord, len(groups))
	index := 0
	for _, word := range words {
		for index+1 < len(groups) && (word.Start+word.End)/2 >= (groups[index].End+groups[index+1].Start)/2 {
			index++
		}
		buckets[index] = append(buckets[index], word)
	}
	parts := make([]AssignmentMedia, len(groups))
	for i, group := range groups {
		parts[i] = assignMakePart(media, group, buckets[i], spans, i, uuidv5)
	}
	return parts, nil
}

func assignValidatedSpans(media AssignmentMedia) ([]AssignmentTurn, error) {
	if len(media.SpeechSpans) == 0 || !assignFinite(media.SpeechSeconds) {
		return nil, errors.New("validated assignment speech spans required")
	}
	spans := slices.Clone(media.SpeechSpans)
	last, total := 0.0, 0.0
	for i, span := range spans {
		if !assignFinite(span.Start) || !assignFinite(span.End) || span.Start < last || span.End <= span.Start ||
			span.Start >= media.AudioSeconds || span.End-media.AudioSeconds > 0.1+1.0/16000 {
			return nil, errors.New("invalid assignment VAD span")
		}
		last, total = span.End, total+(span.End-span.Start)
		spans[i].End = min(span.End, media.AudioSeconds)
	}
	if math.Abs(total-media.SpeechSeconds) > 1.0/16000+1e-9 {
		return nil, errors.New("assignment VAD union disagrees with speech accounting")
	}
	return spans, nil
}

func assignVADGroups(spans []AssignmentTurn, capSeconds float64) ([]AssignmentTurn, error) {
	var merged []AssignmentTurn
	for _, span := range spans {
		if !assignFinite(span.Start) || !assignFinite(span.End) || span.End < span.Start {
			return nil, errors.New("invalid assignment speech span")
		}
		if len(merged) > 0 {
			last := &merged[len(merged)-1]
			if span.Start-last.End < 120 && span.End-last.Start <= capSeconds {
				last.End = span.End
				continue
			}
		}
		merged = append(merged, span)
	}
	return assignCapSpans(merged, capSeconds)
}

func assignCapSpans(merged []AssignmentTurn, capSeconds float64) ([]AssignmentTurn, error) {
	var groups []AssignmentTurn
	for _, span := range merged {
		if span.End-span.Start <= capSeconds {
			groups = append(groups, span)
			continue
		}
		for start := span.Start; start < span.End; {
			end := min(start+capSeconds, span.End)
			if end <= start || len(groups) >= assignMaxParts {
				return nil, errors.New("invalid assignment part count")
			}
			groups = append(groups, AssignmentTurn{Start: start, End: end})
			start = end
		}
	}
	if len(groups) == 0 || len(groups) > assignMaxParts {
		return nil, errors.New("invalid assignment part count")
	}
	return groups, nil
}

const assignMaxParts = 128

func assignMakePart(media AssignmentMedia, group AssignmentTurn, words []AssignmentWord, spans []AssignmentTurn,
	index int, uuidv5 func(string) string) AssignmentMedia {
	start, end := group.Start, group.End
	for _, word := range words {
		start, end = min(start, word.Start), max(end, word.End)
	}
	part := media
	part.SegmentID = strings.ReplaceAll(uuidv5("batch-part:"+media.SegmentID+":"+strconv.Itoa(index)), "-", "")
	if part.BatchSegmentID == "" {
		part.BatchSegmentID = media.SegmentID
	}
	part.CaptureAt, part.Duration, part.AudioSeconds = media.CaptureAt+start, end-start, end-start
	part.ConversationID = assignPartConversationID(media, index, uuidv5)
	part.Words = make([]AssignmentWord, len(words))
	for i, w := range words {
		w.Start, w.End = w.Start-start, w.End-start
		part.Words[i] = w
	}
	part.Turns = nil
	for _, turn := range media.Turns {
		if turn.Start < end && turn.End > start {
			turn.Start, turn.End = max(start, turn.Start)-start, min(end, turn.End)-start
			part.Turns = append(part.Turns, turn)
		}
	}
	part.SpeechSeconds = 0
	for _, span := range spans {
		part.SpeechSeconds += max(0, min(end, span.End)-max(start, span.Start))
	}
	return part
}

func assignPartConversationID(media AssignmentMedia, index int, uuidv5 func(string) string) string {
	if media.CaptureTrust != "untrusted" {
		return media.ConversationID
	}
	name := fmt.Sprintf("%s:%.0f:%d", media.ConversationID, math.RoundToEven(media.CaptureAt*16000), index)
	return "receipt-part-" + strings.ReplaceAll(uuidv5(name), "-", "")
}

// BuildAssignmentIncoming implements projection.py:293-344. Admission with
// manifest-backed evidence can replace the initial unknown coverage envelope.
func BuildAssignmentIncoming(in AssignmentBuildInput) (AssignmentRow, error) {
	segments, err := BuildAssignmentSegments(in)
	if err != nil {
		return nil, err
	}
	media, binding := in.Media, in.Binding
	var last float64
	for _, segment := range segments {
		last = max(last, assignNumber(segment, "end"))
	}
	start, end := assignAt(media.CaptureAt), assignAt(media.CaptureAt+last)
	row := assignMinimumRow()
	row["id"] = in.UUIDv5URL(assignChunkName(media, binding))
	row["created_at"], row["started_at"], row["finished_at"] = start, start, end
	row["source"], row["client_device_id"], row["client_platform"] = binding.Source, assignOptional(binding.ClientDeviceID), assignOptional(binding.ClientPlatform)
	row["language"] = assignOptional(binding.Language)
	if row["language"] == nil {
		row["language"] = assignOptional(media.Language)
	}
	row["data_protection_level"] = binding.DataProtectionLevel
	row["is_locked"] = binding.Locked && !in.DispatchUnlocked
	row["private_cloud_sync_enabled"] = binding.PrivateCloudSyncEnabled
	if in.Geolocation != nil {
		row["geolocation"] = in.Geolocation
	}
	if media.CaptureTrust != "" {
		row["capture_time_trust"] = media.CaptureTrust
		if media.ConversationID != "" {
			row["id"] = media.ConversationID
		}
		row["clock"], row["sync_clock_run"] = "imported", row["id"]
	}
	row["transcript_segments"] = segments
	row["structured"] = assignMinimumStructured(segments, start.Format("3:04 PM"))
	row["capture_evidence"] = AssignmentRow{"capability": "unknown", "coverage": "unknown",
		"origin": "sync_vad", "reason": "missing_source_position", "version": 1}
	return row, nil
}

func assignOptional(s string) any {
	if s == "" {
		return nil
	}
	return s
}

// utils/sync/capture.py:7-25 uses Python's JSON representation as the
// stable name, including spaces, Unicode escapes and the float's .0 suffix.
func assignChunkName(m AssignmentMedia, b ProjectionBinding) string {
	device := "null"
	if b.ClientDeviceID != "" {
		device = assignPythonQuote(b.ClientDeviceID)
	}
	capture := assignPythonFloat(m.CaptureAt)
	return "[" + strings.Join([]string{assignPythonQuote(m.OwnerID), assignPythonQuote(b.Source), device,
		strconv.FormatBool(b.Locked), capture}, ", ") + "]"
}

func assignPythonFloat(value float64) string {
	magnitude := math.Abs(value)
	if magnitude != 0 && (magnitude < 1e-4 || magnitude >= 1e16) {
		return strconv.FormatFloat(value, 'e', -1, 64)
	}
	text := strconv.FormatFloat(value, 'f', -1, 64)
	if !strings.Contains(text, ".") {
		text += ".0"
	}
	return text
}

func assignPythonQuote(s string) string {
	var out strings.Builder
	out.WriteByte('"')
	for _, r := range s {
		switch r {
		case '\n', '\r', '\t', '\b', '\f', '"', '\\':
			quoted := strconv.QuoteRune(r)
			if r == '"' {
				out.WriteString(`\"`)
			} else {
				out.WriteString(quoted[1 : len(quoted)-1])
			}
		default:
			assignQuoteRune(&out, r)
		}
	}
	out.WriteByte('"')
	return out.String()
}

func assignQuoteRune(out *strings.Builder, r rune) {
	switch {
	case r >= 32 && r < 127:
		out.WriteRune(r)
	case r < 65536:
		fmt.Fprintf(out, "\\u%04x", r)
	default:
		left, right := 0xd800+(r-0x10000)/1024, 0xdc00+(r-0x10000)%1024
		fmt.Fprintf(out, "\\u%04x\\u%04x", left, right)
	}
}

func assignMinimumRow() AssignmentRow {
	row := AssignmentRow{}
	for key := range strings.FieldsSeq(`
		app_id arrival_at audio_timeline backfilled calendar_event calendar_event_id call_id call_platform
		capture_coverage capture_group capture_time_trust capture_timezone client_processing clock content_kind
		conversation_audio episode_id excluded_speakers external_data folder_id geolocation geolocation_scope
		home_hidden home_hidden_reason is_call kind manual_end meeting_dedup_speech_s meeting_duration_s meeting_treatment_reason
		other_participants_location outline_kind processing_conversation_id processing_memory_id processing_state
		record_audio_partial recorded_end recorded_start recording recording_pieces speaker_resolution
		summary_covers_through summary_retryable sync_content_revision sync_relevance tile_state title_locked
		updated_at user_overview v3_derived v3_manual_cut_at v3_process_pending v3_recording_ids v3_rewrites`) {
		row[key] = nil
	}
	for key := range strings.FieldsSeq("apps_results audio_files photos plugins_results suggested_summarization_apps user_corrections") {
		row[key] = []AssignmentRow{}
	}
	for key := range strings.FieldsSeq("deferred discarded imported meeting_treatment_eligible starred transcript_segments_compressed uses_custom_stt") {
		row[key] = false
	}
	row["screenshot_sharing_enabled"], row["visibility"], row["status"] = true, "private", "completed"
	return row
}

func assignMinimumStructured(segments []AssignmentRow, fallbackTime string) AssignmentRow {
	parts := make([]string, len(segments))
	for i, segment := range segments {
		parts[i] = assignText(segment, "text")
	}
	title := strings.Join(strings.Fields(strings.Join(parts, " ")), " ")
	if cut := strings.IndexAny(title, ".!?"); cut >= 0 {
		title = title[:cut+1]
	}
	if chars := []rune(title); len(chars) > 60 {
		title = string(chars[:60])
		if cut := strings.LastIndexByte(title, ' '); cut > 0 {
			title = strings.TrimRight(title[:cut], " ")
		}
	}
	if title == "" {
		title = "Recording · " + fallbackTime
	}
	return AssignmentRow{"title": title, "overview": "", "category": "other", "emoji": "💬",
		"title_provenance": "server_minimum", "sections": []AssignmentRow{}, "action_items": []AssignmentRow{}, "events": []AssignmentRow{}}
}
