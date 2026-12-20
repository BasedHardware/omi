package rules

import (
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

func (s *assignSnapshot) surviving(m assignMatch, current AssignmentRow, existing, incoming []AssignmentRow, origin time.Time,
	live, liveDedupe bool) ([]AssignmentRow, bool) {
	survivors := incoming
	retry := false
	if liveDedupe {
		verified := assignCoveredIndices(incoming, assignObject(s.Incoming["capture_evidence"]), assignObject(current["capture_evidence"]))
		stored := assignTimestampSegments(current, true)
		survivors, retry = assignLiveSurvivors(incoming, stored, verified, current)
		if assignText(current, "record_lane_owner") == "batch_live_v1" && assignTruthy(current["record_projection_revision"]) {
			survivors = assignDonorSurvivors(survivors, s.Incoming, current)
		}
	}
	switch {
	case live && s.Policy.SafetyWAL:
		survivors = assignFuzzySurvivors(existing, survivors)
	case !liveDedupe:
		slop, single := 0.0, 0.0
		if m.target.row != nil && (assignText(assignObject(m.target.row["smart_merge"]), "role") == "survivor" ||
			!assignTruthy(m.target.row["sync_content_revision"])) {
			slop = 600
		}
		if live {
			single = 2
		}
		survivors = assignLegacySurvivors(assignmentTimestamp(origin), existing, survivors, slop, single)
	}
	return assignDropRepeatedRuns(existing, assignDropReplayed(existing, survivors)), retry
}

type assignmentRange struct{ start, end float64 }

func assignSpeechRange(row AssignmentRow) assignmentRange {
	start := assignNumber(row, "timestamp")
	return assignmentRange{start, start + assignSegmentDuration(row)}
}

func (r assignmentRange) rounded() assignmentRange {
	return assignmentRange{assignRoundCentisecond(r.start), assignRoundCentisecond(r.end)}
}

func assignRoundCentisecond(v float64) float64 {
	rounded, err := strconv.ParseFloat(strconv.FormatFloat(v, 'f', 2, 64), 64)
	if err != nil {
		return v
	}
	return rounded
}

// merge_dedupe.py:192-295 performs rounded exact range matching, then
// batch-gated text/clock matching and the narrow single-line live match.
func assignLegacySurvivors(origin float64, existing, incoming []AssignmentRow, slop, single float64) []AssignmentRow {
	if len(existing) == 0 {
		return incoming
	}
	absolute, relative := map[assignmentRange]bool{}, map[assignmentRange]bool{}
	for _, row := range existing {
		absolute[assignSpeechRange(row).rounded()] = true
		relative[assignmentRange{assignNumber(row, "start"), assignNumber(row, "end")}.rounded()] = true
	}
	type candidate struct {
		row          AssignmentRow
		broad, close bool
	}
	var candidates []candidate
	broad := 0
	for _, row := range incoming {
		span := assignSpeechRange(row)
		rel := assignmentRange{span.start - origin, span.end - origin}
		if absolute[span.rounded()] || relative[rel.rounded()] {
			continue
		}
		item := candidate{row, assignTextTimeDuplicate(row, existing, slop), single > 0 && assignTextTimeDuplicate(row, existing, single)}
		if item.broad {
			broad++
		}
		candidates = append(candidates, item)
	}
	applyBroad := broad >= 2 || broad == len(candidates) && broad >= 1
	kept := make([]AssignmentRow, 0, len(candidates))
	for _, item := range candidates {
		if applyBroad && !item.broad || !applyBroad && !item.close {
			kept = append(kept, item.row)
		}
	}
	return kept
}

func assignTextTimeDuplicate(row AssignmentRow, existing []AssignmentRow, slop float64) bool {
	text := assignMergeText(row)
	if utf8.RuneCountInString(text) < 20 && len(strings.Fields(text)) < 4 {
		return false
	}
	span := assignSpeechRange(row)
	duration := max(0, span.end-span.start)
	for _, other := range existing {
		if assignMergeText(other) != text {
			continue
		}
		extent := assignSpeechRange(other)
		otherDuration := max(0, extent.end-extent.start)
		if math.Abs(duration-otherDuration)/max(duration, otherDuration, 1e-3) <= 0.25 &&
			math.Abs(span.start-extent.start) <= slop {
			return true
		}
	}
	return false
}

func assignMergeText(row AssignmentRow) string {
	return strings.Join(strings.Fields(strings.ToLower(assignText(row, "text"))), " ")
}

// live_speech_dedupe.py:260-361 restricts exact repeats to positively proved
// coverage or the same nonempty sync scope before comparing text and ranges.
func assignLiveSurvivors(incoming, stored []AssignmentRow, verified map[int]bool, live AssignmentRow) ([]AssignmentRow, bool) {
	if len(stored) > 4096 {
		return incoming, false
	}
	kept := make([]AssignmentRow, 0, len(incoming))
	retry := false
	lexical := assignLiveLexicalIndex(live)
	for i, row := range incoming {
		if verified[i] && assignLexicalCovered(row, lexical, 1800, false) {
			continue
		}
		if i < 64 && (len(incoming) <= 64 || verified[i]) {
			if duplicate, syncRetry := assignExactLive(row, stored, verified[i]); duplicate {
				retry = retry || syncRetry
				continue
			}
		}
		kept = append(kept, row)
	}
	return kept, retry
}

func assignExactLive(row AssignmentRow, stored []AssignmentRow, verified bool) (bool, bool) {
	scope := assignText(row, "speaker_id_scope")
	if !verified && !strings.HasPrefix(scope, "sync:") {
		return false, false
	}
	text := assignExactText(row)
	if text == "" {
		return false, false
	}
	clock := assignSpeechRange(row)
	var rangeScope, idScope string
	var rangeMatch, idMatch bool
	for _, other := range stored {
		otherScope := assignText(other, "speaker_id_scope")
		otherClock := assignSpeechRange(other)
		if (!verified && scope != otherScope) || otherClock.end <= otherClock.start || assignExactText(other) != text {
			continue
		}
		if clock.end > clock.start && clock.rounded() == otherClock.rounded() {
			rangeMatch, rangeScope = true, otherScope
		}
		if id := assignText(row, "id"); id != "" && id == assignText(other, "id") {
			idMatch, idScope = true, otherScope
		}
	}
	if rangeScope == "" {
		rangeScope = idScope
	}
	return rangeMatch || idMatch, strings.HasPrefix(rangeScope, "sync:") || strings.HasPrefix(rangeScope, "legacy-conversation:")
}

func assignExactText(row AssignmentRow) string {
	text := assignText(row, "text")
	if utf8.RuneCountInString(text) > 4096 {
		return ""
	}
	return strings.Join(assignLexicalTokens(text), " ")
}

// word_pieces.py:45-78 drops same-stream retries of IDs and contained words.
func assignDropReplayed(existing, incoming []AssignmentRow) []AssignmentRow {
	ids := map[string]bool{}
	for _, row := range existing {
		ids[assignText(row, "id")] = true
	}
	kept := make([]AssignmentRow, 0, len(incoming))
	for _, row := range incoming {
		id := assignText(row, "id")
		if assignText(row, "stt_provider") != "" && assignText(row, "speaker_id_scope") != "" &&
			(id != "" && ids[id] || assignReplayedWord(row, existing)) {
			continue
		}
		ids[id] = true
		kept = append(kept, row)
	}
	return kept
}

func assignReplayedWord(row AssignmentRow, existing []AssignmentRow) bool {
	if !assignOneWord(row) {
		return false
	}
	span := assignSpeechRange(row)
	for _, other := range existing {
		if assignWordStream(row, other) {
			old := assignSpeechRange(other)
			if old.start-0.01 <= span.start && span.end <= old.end+0.01 {
				return true
			}
		}
	}
	return false
}

func assignWordStream(a, b AssignmentRow) bool {
	return assignText(a, "stt_provider") == assignText(b, "stt_provider") &&
		assignText(a, "speaker_id_scope") == assignText(b, "speaker_id_scope") &&
		assignText(a, "speaker") == assignText(b, "speaker")
}

func assignOneWord(row AssignmentRow) bool { return len(strings.Fields(assignText(row, "text"))) == 1 }

type assignmentPhrase struct {
	provider string
	start    float64
}

func assignDropRepeatedRuns(existing, incoming []AssignmentRow) []AssignmentRow {
	phrases := map[[3]string][]assignmentPhrase{}
	for _, row := range existing {
		if provider := assignText(row, "stt_provider"); provider != "" && !assignOneWord(row) {
			for gram := range assignTrigrams(assignTokens(assignText(row, "text"), false)) {
				phrases[gram] = append(phrases[gram], assignmentPhrase{provider, assignNumber(row, "timestamp")})
			}
		}
	}
	if len(phrases) == 0 {
		return incoming
	}
	kept := make([]AssignmentRow, 0, len(incoming))
	for i := 0; i < len(incoming); {
		j := i + 1
		for j < len(incoming) && assignOneWord(incoming[j]) && assignOneWord(incoming[j-1]) &&
			assignWordStream(incoming[j], incoming[j-1]) &&
			assignNumber(incoming[j], "timestamp")-assignNumber(incoming[j-1], "timestamp") < 3 {
			j++
		}
		if !assignRepeatedRun(incoming[i:j], phrases) {
			kept = append(kept, incoming[i:j]...)
		}
		i = j
	}
	return kept
}

func assignRepeatedRun(run []AssignmentRow, phrases map[[3]string][]assignmentPhrase) bool {
	provider := assignText(run[0], "stt_provider")
	if provider == "" || !assignOneWord(run[0]) {
		return false
	}
	var tokens []string
	for _, row := range run {
		tokens = append(tokens, assignTokens(assignText(row, "text"), false)...)
	}
	if len(tokens) < 5 {
		return false
	}
	start := assignNumber(run[0], "timestamp")
	covered := map[int]bool{}
	for i := 0; i+2 < len(tokens); i++ {
		for _, phrase := range phrases[[3]string{tokens[i], tokens[i+1], tokens[i+2]}] {
			if phrase.provider != provider && math.Abs(phrase.start-start) <= 600 {
				covered[i], covered[i+1], covered[i+2] = true, true, true
				break
			}
		}
	}
	return float64(len(covered))/float64(len(tokens)) >= 0.7
}
