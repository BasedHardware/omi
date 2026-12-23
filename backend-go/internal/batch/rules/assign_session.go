package rules

import (
	"maps"
	"slices"
	"strings"
	"time"
)

// SessionSpan is one capture-ordered speech result. Gaps between spans retain
// live text. An unfinished chunk contributes no replacement interval.
type SessionSpan struct {
	Start, End float64
	Scope      string
	Incoming   AssignmentRow
}

// RebuildSession applies the existing record-placement and protected remap
// rules to the session's completed spans. The current document supplies live
// text and manual assignments as of the same transaction as the write.
func RebuildSession(current AssignmentRow, origin time.Time, spans []SessionSpan) []AssignmentRow {
	oldOrigin := assignmentTimestamp(assignTime(current, "started_at"))
	newOrigin := assignmentTimestamp(origin)
	segments := assignList(current["transcript_segments"])
	if oldOrigin != newOrigin {
		moved := make([]AssignmentRow, len(segments))
		for i, segment := range segments {
			row := maps.Clone(segment)
			row["start"] = assignNumber(segment, "start") + oldOrigin - newOrigin
			row["end"] = assignNumber(segment, "end") + oldOrigin - newOrigin
			moved[i] = row
		}
		segments = moved
	}
	allocator := newAssignmentSpeakers(segments)
	receipt := maps.Clone(assignObject(current["manual_speaker_assignments"]))
	if receipt == nil {
		receipt = AssignmentRow{}
	}
	for _, span := range spans {
		interval := AssignmentReplacement{Start: span.Start, End: span.End}
		var retained, replaceable []AssignmentRow
		scope := span.Scope
		for _, segment := range segments {
			source := assignText(segment, "speaker_id_scope")
			if strings.HasPrefix(source, "final:batch:") && source != scope {
				retained = append(retained, segment)
			} else {
				replaceable = append(replaceable, segment)
			}
		}
		outside, covered := assignCoveredRecord(replaceable, interval, newOrigin)
		retained = append(retained, outside...)
		replacement := assignPlaceRecord(span.Incoming, segments, false, newOrigin, allocator)
		if len(covered) != 0 && assignProtectedRecord(current, covered, receipt) {
			replacement = assignRemapRecord(span.Incoming, covered, replacement, receipt, allocator)
		}
		retained = append(retained, replacement...)
		segments = retained
	}
	slices.SortStableFunc(segments, assignRecordOrder)
	return assignApplyManual(segments, receipt)
}

// SessionPlaceholderStructured supplies the same required public row shape
// as batch assignment while the session has no transcript to title.
func SessionPlaceholderStructured(start time.Time) AssignmentRow {
	return assignMinimumStructured(nil, start.Format("3:04 PM"))
}

// historicalAge mirrors backend/config/historical_tier.py: older speech gets no automatic notes.
const historicalAge = 72 * time.Hour

// AdmitSessionV3 makes a session's new row hidden v3 input when its source allows it, as
// triggers.mark_new does. A row without words owes the builder nothing, so PublishSessionV3
// marks it pending later.
func AdmitSessionV3(row AssignmentRow, now time.Time) {
	assignMarkV3(row, now)
	if !assignTruthy(row["recording"]) {
		return
	}
	for _, field := range []string{"v3_pending", "v3_pending_since", "v3_speech_landed_at"} {
		delete(row, field)
	}
	row["status"], row["sync_live_target"] = "completed", false
}

// PublishSessionV3 completes a transcript write to a v3 source: the mark that owes the
// builder a pass commits with the words. The session's own row also gets the recorded
// span and clock the builder matches captures on, and the historical tier.
func PublishSessionV3(fields, stored AssignmentRow, own bool, now time.Time) {
	fields["v3_pending"], fields["v3_speech_landed_at"] = true, now
	fields["v3_pending_since"] = assignFirstTime(assignTime(stored, "v3_pending_since"), now)
	if !own {
		if assignTruthy(stored["sync_live_target"]) || !assignTruthy(stored["sync_content_revision"]) {
			fields["sync_live_target"] = true
		}
		return
	}
	span := maps.Clone(fields)
	span["capture_time_trust"], span["arrival_at"] = stored["capture_time_trust"], stored["arrival_at"]
	assignWriteSpan(span, nil)
	for _, field := range []string{"recorded_start", "recorded_end", "arrival_at", "clock"} {
		fields[field] = span[field]
	}
	if assignText(stored, "capture_time_trust") != "untrusted" && now.Sub(assignTime(fields, "started_at")) > historicalAge {
		fields["processing_tier"], fields["terminal_no_derived_effects"] = "historical", true
		fields["summary_due_at"], fields["deferred"] = nil, false
	}
}
