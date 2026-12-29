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
	// Rescued words had one more vendor send long after the recording. They may only join a
	// card the owner already sees.
	Rescued bool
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

// sessionLines is the transcript being rebuilt, in order. It indexes each line by scope and
// time once, because a long recording has thousands of spans and of lines.
type sessionLines struct {
	rows     []AssignmentRow // nil once replaced
	owned    map[string][]int
	fallback map[string]string
	other    []sessionLineTime // lines no upload wrote
	origin   float64
}

type sessionLineTime struct {
	at         int
	start, end float64
}

func (l *sessionLines) add(rows []AssignmentRow) {
	for _, row := range rows {
		at, source := len(l.rows), assignText(row, "speaker_id_scope")
		if scope, ok := l.fallback[source]; ok {
			source = scope
		}
		l.rows = append(l.rows, row)
		l.owned[source] = append(l.owned[source], at)
		if !strings.HasPrefix(source, "final:batch:") {
			l.other = append(l.other, sessionLineTime{at, assignNumber(row, "start") + l.origin, assignNumber(row, "end") + l.origin})
		}
	}
}

// take removes and returns the lines span owns. A chunk always owns its own
// earlier output. Any other line must share time with the span and lie wholly
// inside the merged cover: outside it, a line holds words that no result
// carries. The seam only picks the owner of a line centered on a join.
func (l *sessionLines) take(span SessionSpan, cover []assignmentRange) []AssignmentRow {
	owned := l.owned[span.Scope]
	delete(l.owned, span.Scope)
	for _, line := range l.other {
		mid := (line.start + line.end) / 2
		if line.start < span.End && line.end > span.Start && mid >= span.Start-sessionSeam && mid < span.End+sessionSeam &&
			slices.ContainsFunc(cover, func(c assignmentRange) bool { return line.start >= c.start && line.end <= c.end }) {
			owned = append(owned, line.at)
		}
	}
	slices.Sort(owned)
	var taken []AssignmentRow
	for _, at := range owned {
		if l.rows[at] != nil {
			taken, l.rows[at] = append(taken, l.rows[at]), nil
		}
	}
	return taken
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

// FallbackScope is the scope a chunk's lines carry when its vendor sent no speaker turns.
// It is empty for a span no chunk wrote.
func FallbackScope(scope string) string {
	key, ok := strings.CutPrefix(scope, "final:batch:")
	if !ok {
		return ""
	}
	return "sync:" + key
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
	lines := sessionLines{owned: make(map[string][]int), origin: newOrigin}
	// Without diarization a vendor chunk emits sync:<key>. Index it
	// under its own span, leaving unrelated legacy sync lines replaceable.
	lines.fallback = make(map[string]string)
	for _, span := range spans {
		if scope := FallbackScope(span.Scope); scope != "" {
			lines.fallback[scope] = span.Scope
		}
	}
	lines.add(segments)
	for _, span := range spans {
		covered := lines.take(span, cover)
		replacement := assignPlaceRecord(span.Incoming, nil, false, newOrigin, allocator)
		if len(covered) != 0 && assignProtectedRecord(current, covered, receipt) {
			replacement = sessionKeepAnnotated(span.Incoming, covered, replacement, receipt, allocator)
		}
		lines.add(replacement)
	}
	segments = slices.DeleteFunc(lines.rows, func(row AssignmentRow) bool { return row == nil })
	slices.SortStableFunc(segments, assignRecordOrder)
	if assignTruthy(current["has_transcript_corrections"]) {
		sessionKeepOrder(stored, segments)
	}
	return assignApplyManual(segments, receipt)
}

// sessionKeepOrder puts new lines after the stored ones. An owner's text
// correction names a line without an id of its own by position, so a line
// inserted before it would make readers drop every correction
// (preserves_correction_anchors in Python).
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
	if assignText(stored, "capture_time_trust") != "untrusted" && HistoricalCapture(assignTime(fields, "started_at"), now) {
		stampHistorical(fields)
	}
}

// HistoricalCapture reports whether trusted speech is past the age Python writes automatic notes for.
func HistoricalCapture(start, now time.Time) bool { return now.Sub(start) > historicalAge }

func stampHistorical(fields AssignmentRow) {
	fields["processing_tier"], fields["terminal_no_derived_effects"] = "historical", true
	fields["summary_due_at"], fields["deferred"] = nil, false
}

// SettleHistoricalSession mirrors backend/utils/conversations/historical_batch.py stamp_batch for
// a Home row's first text: the speech names the row, and the owner's open asks for the summary.
func SettleHistoricalSession(fields, stored AssignmentRow) {
	stampHistorical(fields)
	fields["summary_blocked_reason"] = "historical_on_open"
	fields["summary_title_provenance"], fields["summary_first_pending_at"] = nil, nil
	if assignAny(stored, "user_title", "user_overview") {
		return
	}
	start := assignTime(fields, "started_at")
	structured := assignMinimumStructured(assignList(fields["transcript_segments"]), start.Format("3:04 PM"))
	structured["title_provenance"] = "historical_minimum"
	fields["structured"] = structured
	if assignTruthy(stored["is_locked"]) {
		fields["is_locked"] = true // the Home card built from these fields must stay blank
	}
}
