package rules

import (
	"cmp"
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

// AssignmentMedia supplies one committed worker payload, or a part derived
// from it by SplitAssignmentMedia. Words are on this unit's audio clock.
type AssignmentMedia struct {
	SegmentID, BatchSegmentID, OwnerID, ConversationID, TimingStore, CaptureTrust string
	CaptureAt, Duration, AudioSeconds, SpeechSeconds                              float64
	Words                                                                         []AssignmentWord
	Turns, SpeechSpans                                                            []AssignmentTurn
	RequiresAdmission                                                             bool
	RecoveryVersion                                                               int
	Provider, Language                                                            string
}

// AssignmentWord is a model token with its clock and optional vendor label.
type AssignmentWord struct {
	Text, Speaker string
	Start, End    float64
}

// AssignmentTurn is one exclusive diarization interval. Speech spans use the
// same geometry without a speaker label.
type AssignmentTurn struct {
	Speaker    string
	Start, End float64
}

// AssignmentBuildInput carries the result and the frozen incoming-row policy.
type AssignmentBuildInput struct {
	Media                                                            AssignmentMedia
	Binding                                                          ProjectionBinding
	RecordOrigin, AuthoritativeLabels, VendorTurns, DispatchUnlocked bool
	Geolocation                                                      AssignmentRow
	UUIDv5URL                                                        func(string) string
}

// BuildAssignmentSegments implements projection_segments.py:18-62 and
// projection_parts.py:11-51.
func BuildAssignmentSegments(in AssignmentBuildInput) ([]AssignmentRow, error) {
	words, err := assignBoundedWords(in.Media)
	if err != nil {
		return nil, err
	}
	if in.UUIDv5URL == nil {
		return nil, errors.New("assignment requires UUIDv5")
	}
	vendor := in.Media.RecoveryVersion == 1 && len(in.Media.Turns) > 0 && in.VendorTurns
	authoritative := (in.RecordOrigin || in.AuthoritativeLabels) && (in.Media.RecoveryVersion != 1 || vendor)
	if in.Media.RecoveryVersion != 1 {
		if err := assignAlignWords(words, in.Media.Turns); err != nil {
			return nil, err
		}
	}
	assignFillSpeakers(words, in.Media.SegmentID, authoritative)
	groups := assignGroupWords(words)
	result := make([]AssignmentRow, len(groups))
	offset := words[0].Start
	for i, group := range groups {
		group.Start = (group.Start - offset) + offset
		group.End = (group.End - offset) + offset
		if group.End-group.Start > maxVADAudioSeconds {
			return nil, errors.New("segment_over_cap")
		}
		// Undoing the grouper offset can leave sub-sample roundoff at EOF.
		if !(group.Start >= 0 && group.Start <= group.End && group.End <= in.Media.AudioSeconds+1e-9) {
			return nil, errors.New("transcript_clock")
		}
		result[i] = assignBuildSegment(in, group, i, authoritative, vendor)
	}
	return result, nil
}

func assignBoundedWords(media AssignmentMedia) ([]AssignmentWord, error) {
	duration := media.AudioSeconds
	if !(duration > 0 && duration <= maxVADAudioSeconds) || math.Abs(duration-media.Duration) > 0.1+1.0/16000+1e-9 {
		return nil, errors.New("result duration differs from capture")
	}
	if len(media.Words) == 0 || len(media.Words) > 50000 {
		return nil, errors.New("invalid assignment word count")
	}
	words := slices.Clone(media.Words)
	for i, word := range words {
		if !assignFinite(word.Start) || !assignFinite(word.End) || word.Start < 0 ||
			word.End < word.Start || word.End > duration+0.01 || strings.TrimSpace(word.Text) == "" ||
			(i > 0 && word.Start < words[i-1].Start) {
			return nil, errors.New("invalid assignment word clock")
		}
		words[i].Start = min(word.Start, duration)
		words[i].End = min(word.End, duration)
	}
	return words, nil
}

func assignFinite(v float64) bool { return !math.IsNaN(v) && !math.IsInf(v, 0) }

func assignAlignWords(words []AssignmentWord, turns []AssignmentTurn) error {
	ordered := slices.Clone(turns)
	slices.SortStableFunc(ordered, func(a, b AssignmentTurn) int {
		return cmp.Compare(a.Start, b.Start)
	})
	for i, turn := range ordered {
		if !assignFinite(turn.Start) || !assignFinite(turn.End) || turn.End <= turn.Start ||
			(i > 0 && ordered[i-1].End > turn.Start) {
			return errors.New("invalid assignment turn")
		}
	}
	for i, word := range words {
		words[i].Speaker = assignWordSpeaker(word, ordered)
	}
	return nil
}

// final_pass_assignment.py:15-41 prefers overlap, midpoint containment and
// then the earlier turn.
func assignWordSpeaker(word AssignmentWord, ordered []AssignmentTurn) string {
	index := max(0, sortTurnAfter(ordered, word.Start)-1)
	best, overlapBest, midpointBest := "", 0.0, false
	mid := (word.Start + word.End) / 2
	for _, turn := range ordered[index:] {
		if turn.Start > word.End {
			break
		}
		overlap := min(word.End, turn.End) - max(word.Start, turn.Start)
		midpoint := turn.Start <= mid && mid < turn.End
		if overlap > 0 && (overlap > overlapBest || overlap == overlapBest && midpoint && !midpointBest) {
			best, overlapBest, midpointBest = turn.Speaker, overlap, midpoint
		}
	}
	return best
}

func sortTurnAfter(ordered []AssignmentTurn, start float64) int {
	lo, hi := 0, len(ordered)
	for lo < hi {
		mid := lo + (hi-lo)/2
		if ordered[mid].Start <= start {
			lo = mid + 1
		} else {
			hi = mid
		}
	}
	return lo
}

func assignFillSpeakers(words []AssignmentWord, id string, authoritative bool) {
	gap, inGap := 0, false
	for i, word := range words {
		switch {
		case word.Start == word.End:
			words[i].Speaker = "BATCH_UNASSIGNED_" + id + "_point_" + strconv.Itoa(i)
			inGap = false
		case word.Speaker == "" && authoritative:
			if !inGap {
				gap++
			}
			inGap = true
			words[i].Speaker = "BATCH_UNASSIGNED_" + id + "_" + strconv.Itoa(gap)
		default:
			inGap = false
		}
	}
	for i, word := range words {
		if word.Speaker == "" {
			words[i].Speaker = assignAdjacentSpeaker(words, i)
		}
	}
}

// pre_recorded.py:1508-1659 fills gaps only on the legacy policy and combines
// same-label runs under the 30-second limit.
func assignAdjacentSpeaker(words []AssignmentWord, i int) string {
	var previous, next AssignmentWord
	if i > 0 {
		previous = words[i-1]
	}
	if i+1 < len(words) {
		next = words[i+1]
	}
	switch {
	case next.Speaker != "" && previous.Speaker != "":
		if previous.Speaker == next.Speaker || words[i].Start-previous.End < next.Start-words[i].End {
			return previous.Speaker
		}
		return next.Speaker
	case previous.Speaker != "":
		return previous.Speaker
	case next.Speaker != "":
		return next.Speaker
	default:
		return "SPEAKER_00"
	}
}

func assignGroupWords(words []AssignmentWord) []AssignmentWord {
	var groups []AssignmentWord
	for _, word := range words {
		for _, entry := range assignSplitWord(word) {
			if len(groups) > 0 {
				last := &groups[len(groups)-1]
				if last.Speaker == entry.Speaker && entry.Start-last.End < 30 && entry.End-last.Start < 30 {
					last.End = max(last.End, entry.End)
					last.Text = assignJoin(last.Text, entry.Text)
					continue
				}
			}
			groups = append(groups, entry)
		}
	}
	return groups
}

func assignSplitWord(word AssignmentWord) []AssignmentWord {
	word.Text = strings.TrimSpace(word.Text)
	duration, fields := word.End-word.Start, strings.Fields(word.Text)
	count := min(int(math.Ceil(duration/30)), len(fields))
	if count <= 1 {
		return []AssignmentWord{word}
	}
	chunks := make([]AssignmentWord, count)
	offset, chunkDuration := 0, duration/float64(count)
	for i := range chunks {
		size := len(fields) / count
		if i < len(fields)%count {
			size++
		}
		chunks[i] = AssignmentWord{Speaker: word.Speaker, Text: strings.Join(fields[offset:offset+size], " "),
			Start: word.Start + float64(i)*chunkDuration, End: word.Start + float64(i+1)*chunkDuration}
		offset += size
	}
	chunks[count-1].End = word.End
	return chunks
}

func assignBuildSegment(in AssignmentBuildInput, g AssignmentWord, index int, authoritative, vendor bool) AssignmentRow {
	scope := "sync:" + in.Media.SegmentID
	status, match := any("unknown"), any(nil)
	if authoritative {
		id := in.Media.BatchSegmentID
		if id == "" {
			id = in.Media.SegmentID
		}
		scope = "final:batch:" + id
		status, match = "no_match", "batch_pyannote"
		if vendor {
			match = "batch_vendor"
		}
		if strings.HasPrefix(g.Speaker, "BATCH_UNASSIGNED_") {
			status, match = "ambiguous", "batch_abstention"
		}
	}
	speakerID := assignProviderSpeakerID(g.Speaker)
	var provider, original any
	if in.Media.Provider != "" {
		provider = in.Media.Provider
	}
	if in.Media.TimingStore != "" {
		original = AssignmentRow{"id": speakerID, "scope": scope, "provider": provider, "timing_store": in.Media.TimingStore}
	}
	row := AssignmentRow{
		"id":   in.UUIDv5URL("batch:" + in.Media.SegmentID + ":" + strconv.Itoa(index)),
		"text": assignBrand(assignCapitalize(strings.TrimSpace(g.Text))), "start": g.Start, "end": g.End,
		"speaker": g.Speaker, "speaker_id": speakerID, "speaker_id_scope": scope, "stt_provider": provider,
		"is_user": false, "person_id": nil, "translations": []AssignmentRow{},
		"speaker_identity_status": status, "speaker_match_source": match, "speaker_label_source": nil,
		"speech_profile_processed": true,
	}
	if original != nil {
		row["provider_speaker"] = original
	}
	return row
}

func assignProviderSpeakerID(label string) int {
	_, suffix, _ := strings.Cut(label, "_")
	id, err := strconv.Atoi(strings.TrimSpace(suffix))
	if err != nil {
		return 0
	}
	return id
}

func assignCapitalize(s string) string {
	if s == "" {
		return s
	}
	r, width := utf8.DecodeRuneInString(s)
	return string(unicode.ToTitle(r)) + s[width:]
}

func assignBrand(text string) string {
	var out strings.Builder
	runes := []rune(text)
	for i := 0; i < len(runes); {
		n, term := assignBrandAt(runes, i)
		if n == 0 {
			out.WriteRune(runes[i])
			i++
			continue
		}
		out.WriteString(term)
		i += n
	}
	return out.String()
}

func assignBrandAt(s []rune, i int) (int, string) {
	if i > 0 && (assignWordRune(s[i-1]) || unicode.IsMark(s[i-1]) || strings.ContainsRune("./@#?&=+-", s[i-1])) {
		return 0, ""
	}
	for _, pair := range [][2]string{{"omies", "Omis"}, {"omie's", "Omi's"}, {"omie’s", "Omi's"}, {"omie", "Omi"},
		{"omis", "Omis"}, {"omi's", "Omi's"}, {"omi’s", "Omi's"}, {"omi", "Omi"}} {
		n := utf8.RuneCountInString(pair[0])
		if i+n <= len(s) && strings.EqualFold(string(s[i:i+n]), pair[0]) && assignBrandBoundary(s, i+n) {
			return n, pair[1]
		}
	}
	return 0, ""
}

func assignBrandBoundary(s []rune, i int) bool {
	if i == len(s) {
		return true
	}
	if assignWordRune(s[i]) || unicode.IsMark(s[i]) || strings.ContainsRune("/@", s[i]) {
		return false
	}
	return i+1 == len(s) || !strings.ContainsRune(".?&=+-", s[i]) || !assignWordRune(s[i+1])
}

func assignWordRune(r rune) bool { return unicode.IsLetter(r) || unicode.IsNumber(r) || r == '_' }
