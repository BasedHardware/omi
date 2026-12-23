package rules

import (
	"cmp"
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

// sessionSeam absorbs clock rounding where two chunks touch. It only joins
// chunks. Time past their outer edges is never covered.
const sessionSeam = 0.1

// sessionCover merges the spans into the time their results can replace.
func sessionCover(spans []SessionSpan) []assignmentRange {
	ranges := make([]assignmentRange, 0, len(spans))
	for _, span := range spans {
		ranges = append(ranges, assignmentRange{start: span.Start, end: span.End})
	}
	slices.SortFunc(ranges, func(a, b assignmentRange) int { return cmp.Compare(a.start, b.start) })
	cover := ranges[:0]
	for _, next := range ranges {
		if last := len(cover) - 1; last >= 0 && next.start <= cover[last].end+sessionSeam {
			cover[last].end = max(cover[last].end, next.end)
		} else {
			cover = append(cover, next)
		}
	}
	return cover
}

// sessionReplaces reports whether span owns an existing segment. A chunk always
// owns its own earlier output. Any other line must share time with the span and
// lie wholly inside the merged cover: outside it, a line holds words that no
// result carries. The seam only picks the owner of a line centered on a join.
func sessionReplaces(segment AssignmentRow, span SessionSpan, cover []assignmentRange, origin float64) bool {
	source := assignText(segment, "speaker_id_scope")
	if source == span.Scope {
		return true
	}
	start, end := assignNumber(segment, "start")+origin, assignNumber(segment, "end")+origin
	mid := (start + end) / 2
	return !strings.HasPrefix(source, "final:batch:") && start < span.End && end > span.Start &&
		mid >= span.Start-sessionSeam && mid < span.End+sessionSeam &&
		slices.ContainsFunc(cover, func(c assignmentRange) bool { return start >= c.start && end <= c.end })
}

// sessionKeepAnnotated keeps lines that notes, translations or names refer to,
// and adds what the upload heard besides them. Unlike a native record, an upload
// can hold speech the conversation never had. Lines an earlier flush added are
// remapped apart from the older ones, so replaying the result changes nothing.
func sessionKeepAnnotated(incoming AssignmentRow, covered, heard []AssignmentRow, receipt AssignmentRow, allocator *assignmentSpeakers) []AssignmentRow {
	ids := make(map[string]bool, len(heard))
	for _, line := range heard {
		ids[assignText(line, "id")] = true
	}
	var added, old, out []AssignmentRow
	for _, line := range covered {
		if ids[assignText(line, "id")] {
			added = append(added, line)
		} else {
			old = append(old, line)
		}
	}
	for _, group := range [][]AssignmentRow{added, old} {
		if len(group) != 0 {
			out = append(out, assignRemapRecord(incoming, group, heard, receipt, allocator)...)
		}
	}
	for _, line := range added {
		delete(ids, assignText(line, "id"))
	}
	for _, line := range heard {
		if ids[assignText(line, "id")] && !sessionSaid(line, old) {
			out = append(out, line)
		}
	}
	return out
}

// sessionSaid reports whether the older lines at the same time already carry a
// line's words. Python calls two lines the same from 95% of their words
// (merge_dedupe.py). Any other line is added: repeating a few words is better
// than losing one.
func sessionSaid(line AssignmentRow, old []AssignmentRow) bool {
	var said []string
	overlaps := false
	for _, row := range slices.SortedStableFunc(slices.Values(old), assignRecordOrder) {
		if assignNumber(row, "start") < assignNumber(line, "end") && assignNumber(line, "start") < assignNumber(row, "end") {
			overlaps, said = true, append(said, assignTokens(assignText(row, "text"), true)...)
		}
	}
	words := assignTokens(assignText(line, "text"), true)
	return overlaps && len(words)-assignSequenceMatches(words, said) <= len(words)/20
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
	stored := segments
	allocator := newAssignmentSpeakers(segments)
	receipt := maps.Clone(assignObject(current["manual_speaker_assignments"]))
	if receipt == nil {
		receipt = AssignmentRow{}
	}
	cover := sessionCover(spans)
	for _, span := range spans {
		var retained, covered []AssignmentRow
		for _, segment := range segments {
			if sessionReplaces(segment, span, cover, newOrigin) {
				covered = append(covered, segment)
			} else {
				retained = append(retained, segment)
			}
		}
		replacement := assignPlaceRecord(span.Incoming, segments, false, newOrigin, allocator)
		if len(covered) != 0 && assignProtectedRecord(current, covered, receipt) {
			replacement = sessionKeepAnnotated(span.Incoming, covered, replacement, receipt, allocator)
		}
		retained = append(retained, replacement...)
		segments = retained
	}
	slices.SortStableFunc(segments, assignRecordOrder)
	if assignTruthy(current["has_transcript_corrections"]) {
		sessionKeepOrder(stored, segments)
	}
	return assignApplyManual(segments, receipt)
}

// sessionKeepOrder puts new lines after the stored ones. An owner's text
// correction names its line by position, so a line inserted before it would
// make readers drop every correction (preserves_correction_anchors in Python).
func sessionKeepOrder(stored, segments []AssignmentRow) {
	position := make(map[string]int, len(stored))
	for i, line := range stored {
		position[assignText(line, "id")] = i
	}
	at := func(line AssignmentRow) int {
		if i, ok := position[assignText(line, "id")]; ok {
			return i
		}
		return len(stored)
	}
	slices.SortStableFunc(segments, func(a, b AssignmentRow) int { return cmp.Compare(at(a), at(b)) })
}

// SessionPlaceholderStructured supplies the same required public row shape
// as batch assignment while the session has no transcript to title.
func SessionPlaceholderStructured(start time.Time) AssignmentRow {
	return assignMinimumStructured(nil, start.Format("3:04 PM"))
}
