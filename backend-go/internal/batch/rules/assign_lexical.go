package rules

import (
	"cmp"
	"maps"
	"math"
	"slices"
	"sort"
	"strings"
	"unicode"
	"unicode/utf8"
)

type assignmentLexicalLine struct {
	span   assignmentRange
	text   string
	tokens []string
}

func assignLexicalTokens(text string) []string {
	text = strings.ReplaceAll(strings.ToLower(text), "ß", "ss")
	runes := []rune(text)
	var result []string
	for i := 0; i < len(runes); {
		if !assignWordRune(runes[i]) {
			i++
			continue
		}
		j := i + 1
		for j < len(runes) && (assignWordRune(runes[j]) || runes[j] == '\'' && j+1 < len(runes) && assignWordRune(runes[j+1])) {
			j++
		}
		result = append(result, string(runes[i:j]))
		i = j
	}
	return result
}

func assignTrigrams(tokens []string) map[[3]string]bool {
	grams := map[[3]string]bool{}
	for i := 0; i+2 < len(tokens); i++ {
		grams[[3]string{tokens[i], tokens[i+1], tokens[i+2]}] = true
	}
	return grams
}

func assignLexicalOrder(a, b assignmentLexicalLine) int {
	if k := cmp.Compare(a.span.start, b.span.start); k != 0 {
		return k
	}
	if k := cmp.Compare(a.span.end, b.span.end); k != 0 {
		return k
	}
	return cmp.Compare(a.text, b.text)
}

func (r assignmentRange) midpoint() float64 { return (r.start + r.end) / 2 }

func assignLiveLexicalIndex(live AssignmentRow) []assignmentLexicalLine {
	var rows []assignmentLexicalLine
	for _, row := range assignList(live["transcript_segments"]) {
		scope, text := assignText(row, "speaker_id_scope"), assignText(row, "text")
		if strings.HasPrefix(scope, "sync:") || strings.HasPrefix(scope, "legacy-conversation:") ||
			utf8.RuneCountInString(text) > 4096 {
			continue
		}
		origin := assignmentTimestamp(assignTime(live, "started_at"))
		span := assignmentRange{origin + assignNumber(row, "start"), origin + assignNumber(row, "end")}
		if start, end := assignNumber(row, "audio_capture_start"), assignNumber(row, "audio_capture_end"); end > start &&
			assignNumeric(row, "audio_capture_start") && assignNumeric(row, "audio_capture_end") {
			span = assignmentRange{start, end}
		}
		if span.end > span.start && assignFinite(span.midpoint()) {
			rows = append(rows, assignmentLexicalLine{span, text, assignLexicalTokens(text)})
		}
	}
	slices.SortStableFunc(rows, func(a, b assignmentLexicalLine) int {
		if k := cmp.Compare(a.span.midpoint(), b.span.midpoint()); k != 0 {
			return k
		}
		return assignLexicalOrder(a, b)
	})
	return rows
}

// live_speech_dedupe.py:374-586 ranks bounded windows after checking
// substantive words, corrections, negations, digits and shared trigrams.
func assignLexicalCovered(segment AssignmentRow, index []assignmentLexicalLine, distance float64, placedOnly bool) bool {
	text := assignText(segment, "text")
	span := assignSpeechRange(segment)
	if span.end <= span.start || !assignFinite(span.midpoint()) || utf8.RuneCountInString(text) > 4096 {
		return false
	}
	tokens := assignLexicalTokens(text)
	substantive, protected := assignLexicalCounts(tokens)
	if len(tokens) < 8 || len(tokens) > 256 || len(substantive) < 4 {
		return false
	}
	mid := span.midpoint()
	low := sort.Search(len(index), func(i int) bool { return index[i].span.midpoint() >= mid-distance })
	high := sort.Search(len(index), func(i int) bool { return index[i].span.midpoint() > mid+distance })
	if high-low > 128 {
		return false
	}
	candidates := slices.Clone(index[low:high])
	slices.SortStableFunc(candidates, assignLexicalOrder)
	windows := assignLexicalWindows(candidates, span, substantive, protected, assignTrigrams(tokens), placedOnly)
	slices.SortStableFunc(windows, func(a, b assignmentLexicalLine) int {
		if k := cmp.Compare(math.Abs(a.span.midpoint()-mid), math.Abs(b.span.midpoint()-mid)); k != 0 {
			return k
		}
		return assignLexicalOrder(a, b)
	})
	matches := 0
	for _, win := range windows[:min(len(windows), 16)] {
		covered := assignSequenceMatches(win.tokens, tokens)
		if float64(covered)/float64(len(tokens)) >= 0.85 && float64(covered)/float64(len(win.tokens)) >= 0.75 {
			if !placedOnly {
				return true
			}
			if win.span.rounded() == span.rounded() && slices.Equal(win.tokens, tokens) {
				matches++
			}
		}
	}
	return placedOnly && len(windows) <= 16 && matches == 1
}

func assignLexicalWindows(lines []assignmentLexicalLine, span assignmentRange, substantive, protected map[string]int,
	trigrams map[[3]string]bool, placedOnly bool) []assignmentLexicalLine {
	var eligible []assignmentLexicalLine
	for i, first := range lines {
		current := first
		for j, line := range lines[i:min(i+3, len(lines))] {
			if j > 0 {
				if line.span.start-current.span.end > 15 {
					break
				}
				current.span.end = line.span.end
				current.text += " " + line.text
				current.tokens = append(slices.Clone(current.tokens), line.tokens...)
			}
			if len(current.tokens) > 256 || utf8.RuneCountInString(current.text) > 4096 {
				break
			}
			if assignEligibleWindow(current, span, substantive, protected, trigrams, placedOnly) {
				eligible = append(eligible, current)
			}
		}
	}
	return eligible
}

func assignEligibleWindow(line assignmentLexicalLine, span assignmentRange, substantive, protected map[string]int, trigrams map[[3]string]bool, placedOnly bool) bool {
	duration := line.span.end - line.span.start
	if duration <= 0 {
		return false
	}
	ratio := (span.end - span.start) / duration
	if !placedOnly && (ratio < 0.5 || ratio > 2) {
		return false
	}
	counts, guards := assignLexicalCounts(line.tokens)
	if !maps.Equal(guards, protected) {
		return false
	}
	for token, count := range substantive {
		if counts[token] < count {
			return false
		}
	}
	common := 0
	for gram := range assignTrigrams(line.tokens) {
		if trigrams[gram] {
			common++
		}
	}
	return common >= 2
}

func assignLexicalCounts(tokens []string) (map[string]int, map[string]int) {
	const fillers = " a an the um uh er hmm well basically just so and okay ok "
	const guards = " actually instead rather correction corrected sorry mean meant no not never without neither nor cannot cant can't don't doesn't didn't won't wouldn't isn't aren't wasn't weren't shouldn't couldn't mustn't "
	content, protected := map[string]int{}, map[string]int{}
	for _, token := range tokens {
		if !strings.Contains(fillers, " "+token+" ") {
			content[token]++
		}
		if strings.Contains(guards, " "+token+" ") || strings.ContainsFunc(token, unicode.IsDigit) {
			protected[token]++
		}
	}
	return content, protected
}

func assignDonorSurvivors(incoming []AssignmentRow, source, live AssignmentRow) []AssignmentRow {
	stored := assignTimestampSegments(live, true)
	if len(incoming) > 4096 || len(stored) > 4096 || len(assignList(assignObject(source["capture_evidence"])["receipts"])) > 64 {
		return incoming
	}
	verified := assignCoveredIndices(incoming, assignObject(source["capture_evidence"]), assignObject(live["capture_evidence"]))
	index := assignLiveLexicalIndex(live)
	long := max(len(incoming), len(stored)) > 64
	distance := 1800.0
	if long {
		distance = 90
	}
	kept := make([]AssignmentRow, 0, len(incoming))
	for i, row := range incoming {
		if assignLexicalCovered(row, index, distance, long && !verified[i]) {
			continue
		}
		if i < 64 && (!long || verified[i]) {
			if drop, _ := assignExactLive(row, stored, verified[i]); drop {
				continue
			}
		}
		kept = append(kept, row)
	}
	return kept
}
