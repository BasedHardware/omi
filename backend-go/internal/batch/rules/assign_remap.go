package rules

import (
	"maps"
	"slices"
	"strings"
)

// final_pass_remap.py:25-67 and segment_remap.py:_plan_at_offset preserve old
// clocks, text and IDs, and require one mutually corroborated speaker per line.
func assignRemapRecord(incoming AssignmentRow, covered, newSegments []AssignmentRow, receipt AssignmentRow,
	allocator *assignmentSpeakers) []AssignmentRow {
	overrides := maps.Clone(assignReceiptEntries(receipt, "segments"))
	if overrides == nil {
		overrides = AssignmentRow{}
	}
	receipt["segments"] = overrides
	rejected := assignRejected(receipt)
	for _, original := range covered {
		if decision := assignManualDecision(original, receipt, rejected); decision != nil {
			overrides[assignText(original, "id")] = decision
		}
	}
	if mapped, ok := assignRemapCovered(covered, newSegments); ok {
		return assignApplyManual(mapped, AssignmentRow{"segments": overrides, "voices": receipt["voices"]})
	}
	scope := "final:batch:silence:" + assignText(incoming, "id")
	if len(newSegments) > 0 {
		scope = assignText(newSegments[0], "speaker_id_scope")
	}
	out := make([]AssignmentRow, len(covered))
	for i, original := range covered {
		segment := maps.Clone(original)
		segment["speaker"], segment["speaker_id"], segment["speaker_id_scope"] = "BATCH_UNASSIGNED_"+assignText(original, "id"), -1, scope
		segment["is_user"], segment["person_id"] = false, nil
		segment["speaker_identity_status"], segment["speaker_match_source"] = "ambiguous", "batch_abstention"
		if assignManualSource(original) {
			segment["is_user"], segment["person_id"] = assignTruthy(original["is_user"]), original["person_id"]
		}
		allocator.assign(segment)
		out[i] = segment
	}
	return assignApplyManual(out, receipt)
}

func assignSpeakerFields() []string {
	return []string{"speaker", "speaker_id", "speaker_id_scope", "speaker_identity_status",
		"is_user", "person_id", "speaker_label_source", "speaker_match_source"}
}

func assignRemapCovered(covered, newSegments []AssignmentRow) ([]AssignmentRow, bool) {
	if !assignValidRemapRows(covered) || !assignValidRemapRows(newSegments) {
		return nil, false
	}
	out := make([]AssignmentRow, len(covered))
	ordered := slices.Clone(newSegments)
	slices.SortStableFunc(ordered, assignRecordOrder)
	for i, original := range covered {
		candidates := assignRemapCandidates(original, ordered)
		if len(candidates) == 0 || !assignRemapExplained(original, candidates) {
			return nil, false
		}
		destination := maps.Clone(original)
		for _, field := range assignSpeakerFields() {
			destination[field] = candidates[0][field]
		}
		if assignManualSource(original) || !assignTruthy(original["speaker_match_source"]) && assignTruthy(original["person_id"]) {
			destination["is_user"], destination["person_id"] = assignTruthy(original["is_user"]), original["person_id"]
			source := assignText(original, "speaker_label_source")
			if source == "" {
				source = "manual"
			}
			destination["speaker_label_source"], destination["speaker_match_source"] = source, nil
			status, ok := original["speaker_identity_status"]
			if !ok {
				status = "unknown"
			}
			destination["speaker_identity_status"] = status
		}
		out[i] = destination
	}
	return out, true
}

func assignValidRemapRows(rows []AssignmentRow) bool {
	ids := map[string]bool{}
	for _, row := range rows {
		id := assignText(row, "id")
		start, end := assignNumber(row, "start"), assignNumber(row, "end")
		if ids[id] || !assignFinite(start) || !assignFinite(end) || start < 0 || start >= end {
			return false
		}
		ids[id] = true
	}
	return true
}

func assignRemapCandidates(source AssignmentRow, ordered []AssignmentRow) []AssignmentRow {
	start, end := assignNumber(source, "start"), assignNumber(source, "end")
	var candidates []AssignmentRow
	examined := 0
	for _, target := range ordered {
		left, right := assignNumber(target, "start"), assignNumber(target, "end")
		if left >= end {
			break
		}
		if right <= start {
			continue
		}
		examined++
		if examined > 512 {
			return nil
		}
		overlap := min(end, right) - max(start, left)
		if overlap/min(end-start, right-left) < 0.5 {
			continue
		}
		if len(candidates) > 0 && left < assignNumber(candidates[len(candidates)-1], "end") {
			return nil
		}
		if len(candidates) > 0 && !assignSameSpeakerFields(candidates[0], target) {
			return nil
		}
		candidates = append(candidates, target)
	}
	return candidates
}

func assignSameSpeakerFields(a, b AssignmentRow) bool {
	for _, field := range assignSpeakerFields() {
		if !assignEqual(a[field], b[field]) {
			return false
		}
	}
	return true
}

func assignRemapExplained(source AssignmentRow, candidates []AssignmentRow) bool {
	src := assignTokens(assignText(source, "text"), true)
	if len(src) == 0 {
		return false
	}
	var combined []string
	for _, target := range candidates {
		tokens := assignTokens(assignText(target, "text"), true)
		if len(tokens) == 0 || len(tokens)-assignSequenceMatches(src, tokens) > len(tokens)/10 {
			return false
		}
		combined = append(combined, tokens...)
	}
	return float64(assignSequenceMatches(src, combined))/float64(len(src)) >= 0.65
}

// SequenceMatcher's autojunk=false mode recursively uses the longest
// contiguous block, with earliest left and then right index on ties.
func assignSequenceMatches(a, b []string) int {
	if len(a) == 0 || len(b) == 0 {
		return 0
	}
	i, j, length := assignLongestBlock(a, b)
	if length == 0 {
		return 0
	}
	return length + assignSequenceMatches(a[:i], b[:j]) + assignSequenceMatches(a[i+length:], b[j+length:])
}

func assignLongestBlock(a, b []string) (int, int, int) {
	index := map[string][]int{}
	for j, token := range b {
		index[token] = append(index[token], j)
	}
	bestI, bestJ, bestLength := 0, 0, 0
	var previous map[int]int
	for i, token := range a {
		next := map[int]int{}
		for _, j := range index[token] {
			length := previous[j-1] + 1
			next[j] = length
			if length > bestLength {
				bestI, bestJ, bestLength = i-length+1, j-length+1, length
			}
		}
		previous = next
	}
	return bestI, bestJ, bestLength
}

func assignTokens(text string, underscore bool) []string {
	text = strings.ToLower(text)
	text = strings.ReplaceAll(text, "ß", "ss")
	return strings.FieldsFunc(text, func(r rune) bool { return !assignWordRune(r) || r == '_' && !underscore })
}
