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
