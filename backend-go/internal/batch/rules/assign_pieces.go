package rules

import (
	"maps"
	"strings"
	"unicode/utf8"
)

// word_pieces.py:141-209 joins only fresh word IDs when no capture evidence
// names the individual pieces. Manual anchors and unplaced pieces stay whole.
func assignJoinWordPieces(segments, survivors []AssignmentRow, receipt AssignmentRow) []AssignmentRow {
	joinable := map[string]bool{}
	for _, row := range survivors {
		joinable[assignText(row, "id")] = true
	}
	protected := assignObject(receipt["segments"])
	last := map[[2]string]AssignmentRow{}
	joined := make([]AssignmentRow, 0, len(segments))
	for _, row := range segments {
		stream := [2]string{assignText(row, "stt_provider"), assignText(row, "speaker_id_scope")}
		if stream[0] == "" || stream[1] == "" || assignText(row, "audio_alignment") == "unplaced" {
			joined = append(joined, row)
			continue
		}
		previous := last[stream]
		if assignCanJoinPiece(previous, row, joinable, protected) {
			assignAbsorbWord(previous, row)
			continue
		}
		last[stream] = row
		joined = append(joined, row)
	}
	return joined
}

func assignCanJoinPiece(previous, word AssignmentRow, joinable map[string]bool, protected AssignmentRow) bool {
	if previous == nil || !assignOneWord(word) || !joinable[assignText(word, "id")] ||
		protected[assignText(word, "id")] != nil || protected[assignText(previous, "id")] != nil {
		return false
	}
	start, end := assignNumber(word, "start"), assignNumber(word, "end")
	if start < assignNumber(previous, "start") || end < assignNumber(previous, "end") || start-assignNumber(previous, "end") >= 3 {
		return false
	}
	text := assignText(previous, "text")
	if utf8.RuneCountInString(text) >= 125 && strings.ContainsRune(".?!", assignLastRune(strings.TrimSpace(text))) {
		return false
	}
	for _, field := range []string{"stt_provider", "speaker_id_scope", "speaker_id", "speaker", "is_user", "person_id", "speaker_match_source",
		"speaker_label_source", "audio_alignment", "audio_capture_run", "speech_profile_processed"} {
		if !assignEqual(previous[field], word[field]) {
			return false
		}
	}
	return true
}

func assignLastRune(s string) rune {
	r, _ := utf8.DecodeLastRuneInString(s)
	return r
}

func assignAbsorbWord(previous, word AssignmentRow) {
	previous["text"] = strings.TrimSpace(assignText(previous, "text")) + " " + strings.TrimSpace(assignText(word, "text"))
	previous["end"] = max(assignNumber(previous, "end"), assignNumber(word, "end"))
	theirs := map[string]string{}
	for _, row := range assignList(word["translations"]) {
		theirs[assignText(row, "lang")] = assignText(row, "text")
	}
	merged := make([]AssignmentRow, 0)
	for _, row := range assignList(previous["translations"]) {
		if text, ok := theirs[assignText(row, "lang")]; ok {
			out := maps.Clone(row)
			out["text"] = assignText(row, "text") + " " + text
			merged = append(merged, out)
		}
	}
	previous["translations"] = merged
	if assignTruthy(previous["audio_source"]) || assignTruthy(word["audio_source"]) {
		previous["audio_source"] = nil
	}
	if assignCaptureWordsTouch(previous, word) {
		previous["audio_capture_start"] = min(assignNumber(previous, "audio_capture_start"), assignNumber(word, "audio_capture_start"))
		previous["audio_capture_end"] = max(assignNumber(previous, "audio_capture_end"), assignNumber(word, "audio_capture_end"))
	} else {
		previous["audio_capture_start"], previous["audio_capture_end"] = nil, nil
	}
	if !assignEqual(previous["provider_speaker"], word["provider_speaker"]) {
		previous["provider_speaker"] = AssignmentRow{"id": -1, "scope": "ambiguous"}
	}
	previous["speaker_grouping_shadow"], previous["speaker_grouping_shadow_expires_at"] = nil, nil
}

func assignCaptureWordsTouch(a, b AssignmentRow) bool {
	return assignNumeric(a, "audio_capture_start") && assignNumeric(a, "audio_capture_end") &&
		assignNumeric(b, "audio_capture_start") && assignNumeric(b, "audio_capture_end") &&
		max(assignNumber(a, "audio_capture_start"), assignNumber(b, "audio_capture_start")) <= min(assignNumber(a, "audio_capture_end"), assignNumber(b, "audio_capture_end"))
}

// end_checkpoint_receipt.py:59-83 only rearms an End for novel pre-cut text.
func assignLateTail(result, current AssignmentRow, existing, survivors []AssignmentRow) {
	cut := assignTime(current, "end_checkpoint_at")
	status := assignText(current, "status")
	if cut.IsZero() || status != "completed" && status != "processing" {
		return
	}
	held := map[string]int{}
	for _, row := range existing {
		for _, word := range assignTailWords(row) {
			held[word]++
		}
	}
	for _, row := range survivors {
		if assignNumber(row, "timestamp") >= assignmentTimestamp(cut) {
			continue
		}
		for _, word := range assignTailWords(row) {
			held[word]--
			if held[word] < 0 {
				result["end_tail_revision"], result["end_tail_pending"] = result["sync_content_revision"], false
				return
			}
		}
	}
}

func assignTailWords(row AssignmentRow) []string {
	words := strings.Fields(strings.ToLower(assignText(row, "text")))
	kept := words[:0]
	for _, word := range words {
		if word = strings.Trim(word, `.,!?;:"'()`); word != "" {
			kept = append(kept, word)
		}
	}
	return kept
}
