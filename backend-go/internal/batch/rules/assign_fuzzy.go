package rules

import (
	"cmp"
	"math"
	"slices"
	"strings"
)

type assignmentWindow struct {
	row        AssignmentRow
	start, end float64
	tokens     []string
	members    []int
}

// merge_dedupe.py:68-190 requires two unambiguous textual anchors to
// establish a shared offset, then corroborates each removal independently.
func assignFuzzySurvivors(existing, incoming []AssignmentRow) []AssignmentRow {
	windows := assignFuzzyWindows(existing)
	offset, confirmed := assignFuzzyOffset(windows, incoming)
	if !confirmed {
		return incoming
	}
	consumed := map[int]bool{}
	kept := make([]AssignmentRow, 0, len(incoming))
	for _, seg := range incoming {
		candidates := assignFuzzyCandidates(windows, seg, consumed, offset)
		if len(candidates) == 0 || len(candidates) > 1 && assignBothUnidentified(seg, candidates[0].row) {
			kept = append(kept, seg)
			continue
		}
		best := slices.MinFunc(candidates, func(a, b assignmentWindow) int {
			start := assignNumber(seg, "timestamp") + offset
			return cmp.Compare(math.Abs(a.start-start), math.Abs(b.start-start))
		})
		for _, id := range best.members {
			consumed[id] = true
		}
	}
	return kept
}

func assignFuzzyCandidates(windows []assignmentWindow, seg AssignmentRow, consumed map[int]bool, offset float64) []assignmentWindow {
	tokens := assignTokens(assignText(seg, "text"), false)
	var candidates []assignmentWindow
	for _, win := range windows {
		if !assignWindowUsed(win, consumed) && math.Abs(assignNumber(seg, "timestamp")+offset-win.start) <= 2 &&
			assignFuzzyCompatible(seg, win) && assignFuzzyText(tokens, win.tokens) {
			candidates = append(candidates, win)
		}
	}
	return candidates
}

func assignFuzzyText(a, b []string) bool {
	count := min(len(a), len(b))
	if count < 8 {
		return false
	}
	if count < 12 {
		return slices.Equal(a, b)
	}
	return 2*float64(assignSequenceMatches(a, b))/float64(len(a)+len(b)) >= 0.95
}

func assignFuzzyWindows(existing []AssignmentRow) []assignmentWindow {
	var ordered []assignmentWindow
	for i, row := range existing {
		if text := assignMergeText(row); text != "" {
			span := assignSpeechRange(row)
			ordered = append(ordered, assignmentWindow{row, span.start, max(span.start, span.end), assignTokens(text, false), []int{i}})
		}
	}
	slices.SortStableFunc(ordered, func(a, b assignmentWindow) int { return cmp.Compare(a.start, b.start) })
	windows := slices.Clone(ordered)
	for i, first := range ordered {
		current := first
		for _, next := range ordered[i+1 : min(i+3, len(ordered))] {
			if next.start-current.end > 15 || !assignSameLiveVoice(first.row, next.row) {
				break
			}
			current.end = max(current.end, next.end)
			current.tokens = append(slices.Clone(current.tokens), next.tokens...)
			current.members = append(slices.Clone(current.members), next.members...)
			windows = append(windows, current)
		}
	}
	return windows
}

func assignFuzzyOffset(windows []assignmentWindow, incoming []AssignmentRow) (float64, bool) {
	var offsets []float64
	used := map[int]bool{}
	texts := map[string]bool{}
	for _, seg := range incoming {
		tokens := assignTokens(assignText(seg, "text"), false)
		key := strings.Join(tokens, " ")
		if len(tokens) < 8 || texts[key] {
			continue
		}
		start := assignNumber(seg, "timestamp")
		if win, ok := assignFuzzyAnchor(windows, seg, tokens, used, start); ok {
			offsets = append(offsets, win.start-start)
			for _, id := range win.members {
				used[id] = true
			}
			texts[key] = true
		}
	}
	slices.Sort(offsets)
	n := len(offsets)
	if n < 2 || offsets[n-1]-offsets[0] > 2 {
		return 0, false
	}
	return (offsets[(n-1)/2] + offsets[n/2]) / 2, true
}

func assignFuzzyAnchor(windows []assignmentWindow, segment AssignmentRow, tokens []string, used map[int]bool, start float64) (assignmentWindow, bool) {
	var best assignmentWindow
	for _, win := range windows {
		if math.Abs(start-win.start) > 90 || !assignFuzzyCompatible(segment, win) || !slices.Equal(tokens, win.tokens) ||
			assignWindowUsed(win, used) {
			continue
		}
		if best.members != nil {
			return assignmentWindow{}, false
		}
		best = win
	}
	return best, best.members != nil
}

func assignWindowUsed(win assignmentWindow, used map[int]bool) bool {
	for _, id := range win.members {
		if used[id] {
			return true
		}
	}
	return false
}

func assignFuzzyCompatible(segment AssignmentRow, win assignmentWindow) bool {
	if assignSameKnownSpeaker(segment, win.row) {
		return true
	}
	a, b := assignSegmentDuration(segment), win.end-win.start
	return assignBothUnidentified(segment, win.row) && a > 0 && b > 0 && math.Abs(a-b)/max(a, b) <= 0.25
}

func assignSameKnownSpeaker(a, b AssignmentRow) bool {
	left, right := assignText(a, "person_id"), assignText(b, "person_id")
	if left != "" || right != "" {
		return left != "" && left == right
	}
	return assignTruthy(a["is_user"]) && assignTruthy(b["is_user"])
}

func assignBothUnidentified(a, b AssignmentRow) bool {
	return !assignAny(a, "person_id", "is_user") && !assignAny(b, "person_id", "is_user")
}

func assignSameLiveVoice(a, b AssignmentRow) bool {
	return assignSameKnownSpeaker(a, b) || assignBothUnidentified(a, b) && assignNumeric(a, "speaker_id") &&
		assignNumber(a, "speaker_id") != 99 && assignEqual(a["speaker_id"], b["speaker_id"]) &&
		assignEqual(a["speaker_id_scope"], b["speaker_id_scope"])
}
