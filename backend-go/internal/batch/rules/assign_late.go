package rules

import (
	"maps"
	"slices"
	"strings"
	"time"
	"unicode"
)

const (
	// lateMinWords and lateMinSeconds mirror NOTES_MIN_WORDS and SHORT_CLIP_MAX_SPEECH_SECONDS
	// in backend/utils/llm/notes_short_clip.py.
	lateMinWords   = 12
	lateMinSeconds = 4.0
	// lateEcho mirrors ECHO_CONTAINMENT in backend/utils/conversations/v3/quality_guards.py:
	// two recognizers rarely agree on every word of the same speech.
	lateEcho = 0.8
)

// historicalCapture mirrors historical_tier.applies: a trusted clock proves the speech too
// old for automatic notes.
func historicalCapture(trust string, start, now time.Time) bool {
	return trust != "untrusted" && !start.IsZero() && now.Sub(start) > historicalAge
}

// LateSession reports whether a session's own row outside v3 holds speech too old for
// automatic notes.
func LateSession(stored AssignmentRow, start, now time.Time) bool {
	return !assignTruthy(stored["recording"]) && historicalCapture(assignText(stored, "capture_time_trust"), start, now)
}

// markHistorical settles all automatic work in the write that carries the speech.
func markHistorical(fields AssignmentRow) {
	fields["processing_tier"], fields["terminal_no_derived_effects"] = "historical", true
	fields["summary_due_at"], fields["deferred"] = nil, false
}

// PublishLateSession marks a late session's row historical, as historical_batch.stamp_batch
// does. Home shows the row once its title stops being the server's stand-in, so a recording
// too short to matter, or one whose words cards already carry, keeps the stand-in and stays
// hidden. Lines in cards use the session's clock.
func PublishLateSession(fields, stored AssignmentRow, cards []AssignmentRow) {
	markHistorical(fields)
	lines := assignList(fields["transcript_segments"])
	if assignTruthy(stored["discarded"]) || !lateSpeechNew(lines, cards, assignText(stored, "language")) {
		return
	}
	fields["summary_blocked_reason"] = "historical_on_open"
	fields["summary_title_provenance"], fields["summary_first_pending_at"] = nil, nil
	if assignTruthy(stored["user_title"]) {
		return
	}
	structured := maps.Clone(assignObject(stored["structured"]))
	if structured == nil {
		structured = AssignmentRow{}
	}
	minimum := assignMinimumStructured(lines, assignTime(fields, "started_at").Format("3:04 PM"))
	structured["title"], structured["title_provenance"] = minimum["title"], "historical_minimum"
	fields["structured"], fields["is_locked"] = structured, assignTruthy(stored["is_locked"])
}

// lateSpeechNew reports whether enough speech is left once the lines other cards carry are
// set aside. The word floor covers known English only, as notes_short_clip_policy.py does.
func lateSpeechNew(lines, cards []AssignmentRow, language string) bool {
	var text []string
	seconds := 0.0
	for _, line := range lines {
		words := strings.Fields(assignText(line, "text"))
		if len(words) == 0 || lateCarried(line, cards) {
			continue
		}
		text = append(text, words...)
		seconds += max(0, assignNumber(line, "end")-assignNumber(line, "start"))
	}
	if len(text) == 0 || seconds < lateMinSeconds {
		return false
	}
	tag, _, _ := strings.Cut(strings.ToLower(strings.ReplaceAll(strings.TrimSpace(language), "_", "-")), "-")
	english := tag == "en" && !strings.ContainsFunc(strings.Join(text, ""), func(r rune) bool {
		return r > unicode.MaxASCII && unicode.IsLetter(r)
	})
	return !english || len(text) >= lateMinWords
}

// lateCarried reports whether the cards' lines at the same time already carry a line's words.
func lateCarried(line AssignmentRow, cards []AssignmentRow) bool {
	start, end := assignNumber(line, "start"), assignNumber(line, "end")
	var near []AssignmentRow
	for _, card := range cards {
		if assignNumber(card, "start") < end && start < assignNumber(card, "end") {
			near = append(near, card)
		}
	}
	slices.SortStableFunc(near, assignRecordOrder)
	var said []string
	for _, card := range near {
		said = append(said, assignTokens(assignText(card, "text"), true)...)
	}
	words := assignTokens(assignText(line, "text"), true)
	return len(near) > 0 && float64(assignSequenceMatches(words, said)) >= lateEcho*float64(len(words))
}

// SessionClock moves a conversation's lines from its own start to a session's.
func SessionClock(lines []any, from, to time.Time) []AssignmentRow {
	shift := assignmentTimestamp(from) - assignmentTimestamp(to)
	moved := make([]AssignmentRow, 0, len(lines))
	for _, line := range assignList(lines) {
		row := AssignmentRow{"text": assignText(line, "text")}
		row["start"], row["end"] = assignNumber(line, "start")+shift, assignNumber(line, "end")+shift
		moved = append(moved, row)
	}
	return moved
}
