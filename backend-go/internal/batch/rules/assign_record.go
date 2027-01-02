package rules

import (
	"cmp"
	"maps"
	"slices"
	"time"
)

// live_projection.py:27-175 replaces the admitted interval without discarding
// annotations or treating uncertain speaker identity as positive evidence.
func (s *assignSnapshot) planReplacement(t assignmentTarget) (AssignmentPlan, error) {
	current := t.row
	if current == nil {
		return AssignmentPlan{}, AssignmentError("record_target_missing")
	}
	if owner := assignText(current, "record_lane_owner"); owner != "batch_live_v1" && owner != "batch_sync_v1" {
		return AssignmentPlan{}, AssignmentError("record_route_owner_changed")
	}
	if err := assignRecordLifecycle(current, true); err != nil {
		return AssignmentPlan{}, err
	}
	span := *s.Replacement
	old := assignList(current["transcript_segments"])
	origin := assignmentTimestamp(assignTime(current, "started_at"))
	retained, covered := assignCoveredRecord(old, span, origin)
	allocator := newAssignmentSpeakers(old)
	newSegments := assignPlaceRecord(s.Incoming, old, span.PreserveExisting, origin, allocator)
	receipt := maps.Clone(assignObject(current["manual_speaker_assignments"]))
	if receipt == nil {
		receipt = AssignmentRow{}
	}
	if len(covered) > 0 && assignProtectedRecord(current, covered, receipt) {
		newSegments = assignRemapRecord(s.Incoming, covered, newSegments, receipt, allocator)
	}
	result := maps.Clone(current)
	retained = append(retained, newSegments...)
	segments := retained
	slices.SortStableFunc(segments, assignRecordOrder)
	result["transcript_segments"] = assignApplyManual(segments, receipt)
	result["manual_speaker_assignments"] = receipt
	result["sync_content_revision"] = int64(assignNumber(current, "sync_content_revision")) + 1
	result["record_projection_revision"] = int64(assignNumber(current, "record_projection_revision")) + 1
	result["has_content"], result["sync_live_target"] = len(segments) > 0, true
	if !assignEqual(current["transcript_segments"], result["transcript_segments"]) {
		assignRearmSummary(current, result, s.Now, s.Policy)
		if assignTruthy(current["recording"]) {
			result["v3_speech_landed_at"] = s.Now
		}
	}
	s.finishRecord(result, current, span, len(newSegments) > 0)
	assignStampEmpty(current, result, span)
	return AssignmentPlan{ConversationID: t.id, Conversation: result, Transcript: assignList(result["transcript_segments"]),
		Survivors: newSegments, Changes: map[string]AssignmentWrite{"conversations/" + t.id: {"update", result}}}, nil
}

func assignRecordLifecycle(current AssignmentRow, replacement bool) error {
	switch {
	case current == nil:
		return AssignmentError("record_target_missing")
	case assignTruthy(current["deleted"]) && replacement:
		return AssignmentError("record_target_retired")
	case assignTruthy(current["deleted"]):
		return AssignmentError("source_deleted")
	case assignTruthy(current["discarded"]) && (!replacement || !assignAutomaticDiscard(current)):
		return AssignmentError("record_target_discarded")
	case assignText(current, "status") != "completed":
		return AssignmentError("record_finalize_pending")
	case assignTruthy(current["uses_custom_stt"]):
		return AssignmentError("record_privacy_changed")
	}
	if level := assignProtection(current); level != "standard" && level != "enhanced" {
		return AssignmentError("record_privacy_changed")
	}
	return nil
}

func assignCoveredRecord(old []AssignmentRow, span AssignmentReplacement, origin float64) ([]AssignmentRow, []AssignmentRow) {
	retained, covered := make([]AssignmentRow, 0, len(old)), make([]AssignmentRow, 0, len(old))
	for _, segment := range old {
		mid := (assignNumber(segment, "start") + assignNumber(segment, "end")) / 2
		if !span.PreserveExisting && mid >= span.Start-origin && mid < span.End-origin {
			covered = append(covered, segment)
		} else {
			retained = append(retained, segment)
		}
	}
	return retained, covered
}

func assignPlaceRecord(incoming AssignmentRow, old []AssignmentRow, preserve bool, origin float64, a *assignmentSpeakers) []AssignmentRow {
	shift := assignmentTimestamp(assignTime(incoming, "started_at")) - origin
	placed := make([]AssignmentRow, 0)
	for _, segment := range assignList(incoming["transcript_segments"]) {
		if preserve && !assignRecordPlaced(segment) {
			continue
		}
		row := maps.Clone(segment)
		row["start"], row["end"] = assignNumber(segment, "start")+shift, assignNumber(segment, "end")+shift
		if preserve && !assignFillEmpty(row, old) {
			continue
		}
		if assignNumber(row, "start") < 0 {
			row["audio_alignment"], row["audio_capture_run"] = "unplaced", nil
		}
		a.assign(row)
		placed = append(placed, row)
	}
	return placed
}

func assignRecordPlaced(row AssignmentRow) bool {
	return assignPlaced(row) && assignNumber(row, "start") >= 0 &&
		(row["audio_alignment"] == nil || row["audio_alignment"] == "placed")
}

func assignFillEmpty(segment AssignmentRow, old []AssignmentRow) bool {
	if !assignRecordPlaced(segment) {
		return false
	}
	for _, row := range old {
		if !assignRecordPlaced(row) || assignNumber(segment, "start") < assignNumber(row, "end") &&
			assignNumber(row, "start") < assignNumber(segment, "end") {
			return false
		}
	}
	return true
}

func assignProtectedRecord(row AssignmentRow, covered []AssignmentRow, receipt AssignmentRow) bool {
	if len(receipt) > 0 || assignAny(row, "has_transcript_corrections", "translation_materializations", "apps_results", "note_claims") ||
		assignHasReferences(row["structured"]) {
		return true
	}
	for _, segment := range covered {
		if assignTruthy(segment["translations"]) || assignManualSource(segment) {
			return true
		}
	}
	return false
}

func assignHasReferences(value any) bool {
	switch v := value.(type) {
	case AssignmentRow:
		for key, child := range v {
			if key == "source_segment_ids" && assignTruthy(child) || assignHasReferences(child) {
				return true
			}
		}
	case []any:
		return slices.ContainsFunc(v, assignHasReferences)
	case []AssignmentRow:
		return slices.ContainsFunc(v, func(row AssignmentRow) bool { return assignHasReferences(row) })
	}
	return false
}

func assignRecordOrder(a, b AssignmentRow) int {
	for _, key := range []string{"start", "end"} {
		if order := cmp.Compare(assignNumber(a, key), assignNumber(b, key)); order != 0 {
			return order
		}
	}
	return cmp.Compare(assignText(a, "id"), assignText(b, "id"))
}

func (s *assignSnapshot) finishRecord(result, current AssignmentRow, span AssignmentReplacement, landed bool) {
	if landed && span.WholeNativeRecord && assignTruthy(current["recording"]) && assignTruthy(current["v3_manual_end_requested"]) &&
		!assignAny(current, "v3_native_manual_stop", "v3_finish_no_pointer_recording", "v3_manual_end") && s.Policy.ManualEndMarker {
		result["v3_manual_end"], result["v3_pending"] = true, true
		result["v3_pending_since"] = assignFirstTime(assignTime(current, "v3_pending_since"), s.Now)
	}
	if landed && assignAutomaticDiscard(current) && !span.RestorePending {
		result["discarded"], result["relevance_decision"] = false, nil
	}
	if finish := assignTime(s.Incoming, "finished_at"); finish.After(assignTime(result, "finished_at")) {
		result["finished_at"] = finish
	}
	if landed {
		assignSummaryDebt(result, s.Now, s.Policy)
	}
}

func assignManualSource(segment AssignmentRow) bool {
	source := assignText(segment, "speaker_label_source")
	return source == "manual" || source == "carried"
}

func assignAutomaticDiscard(row AssignmentRow) bool {
	decision := assignObject(row["relevance_decision"])
	_, curation := row["sync_relevance_user_kept"]
	tier := assignText(decision, "decided_by")
	return assignTruthy(row["discarded"]) && assignText(decision, "verdict") == "discard" &&
		(tier == "rule" || tier == "model" || tier == "jev" || tier == "deterministic") && !curation &&
		!assignTruthy(row["jev_discard_restored"]) && !assignCurated(row)
}

// RearmSummary gives notes that stayed empty another budget with a content write that
// adds words. Like Python, it does so at most twice. It leaves no debt for Python's
// repair: the session outbox owns the retry.
func RearmSummary(stored, fields AssignmentRow, now time.Time) {
	if assignText(stored, "summary_blocked_reason") == "empty_output_exhausted" && assignText(stored, "processing_tier") != "historical" {
		assignRearmSummary(stored, fields, now, AssignmentPolicy{})
		delete(fields, "summary_due_at")
	}
}

func assignRearmSummary(current, result AssignmentRow, now time.Time, policy AssignmentPolicy) {
	if assignText(current, "summary_blocked_reason") != "empty_output_exhausted" ||
		assignNumber(result, "sync_content_revision") <= assignNumber(current, "sync_content_revision") ||
		assignAny(current, "summary_completed_at", "summary_output_present") {
		return
	}
	rearms := int(assignNumber(current, "summary_empty_rearms"))
	if rearms >= 2 {
		result["summary_blocked_reason"], result["summary_due_at"] = "empty_output_lifetime_exhausted", nil
		return
	}
	result["summary_blocked_reason"], result["summary_empty_failures"], result["summary_empty_rearms"] = nil, 0, rearms+1
	result["summary_due_at"] = assignmentTimestamp(now) + policy.SummaryDeadlineSeconds
}

// empty_transcription.py:15-44 records a positive STT-empty receipt fenced to
// the pending generation and the projection revision this write produces.
// Spans from an earlier generation or revision are dropped, not merged.
func assignStampEmpty(current, result AssignmentRow, span AssignmentReplacement) {
	if span.TerminalEmptyOutcome != "silence" && span.TerminalEmptyOutcome != "no_recoverable_speech" {
		return
	}
	const field = "record_transcription_empty"
	previous := assignObject(current[field])
	generation := []any{current["home_transcription_pending_at"], current["episode_transcription_pending_at"]}
	var spans []AssignmentRow
	if previous != nil && assignEqual(previous["pending_generation"], generation) &&
		assignEqual(previous["projection_revision"], current["record_projection_revision"]) {
		for _, prior := range assignList(previous["spans"]) {
			spans = append(spans, maps.Clone(prior))
		}
	}
	spans = append(spans, AssignmentRow{"start": span.Start, "end": span.End})
	slices.SortStableFunc(spans, func(a, b AssignmentRow) int { return cmp.Compare(assignNumber(a, "start"), assignNumber(b, "start")) })
	merged := make([]any, 0, len(spans))
	var last AssignmentRow
	for _, next := range spans {
		if last != nil && assignNumber(next, "start") <= assignNumber(last, "end") {
			last["end"] = max(assignNumber(last, "end"), assignNumber(next, "end"))
			continue
		}
		last = next
		merged = append(merged, next)
	}
	result[field] = AssignmentRow{"version": 1, "projection_revision": result["record_projection_revision"],
		"pending_generation": generation, "spans": merged}
}

// StampSilentRecord adds an empty projection receipt without replacing text.
func StampSilentRecord(row AssignmentRow, start, end float64) {
	assignStampEmpty(row, row, AssignmentReplacement{Start: start, End: end, TerminalEmptyOutcome: "no_recoverable_speech"})
}
