package speakerstailstore

import (
	"cmp"
	"math"
	"slices"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

// Timed words retain byte positions so a cut preserves casing and punctuation.
type timedWord struct {
	key                       string
	at                        float64
	line, left, right, weight int
	repeated, kept            bool
}

func unspaced(r rune) bool {
	return unicode.In(r, unicode.Han, unicode.Hiragana, unicode.Katakana, unicode.Hangul, unicode.Thai, unicode.Lao, unicode.Khmer, unicode.Myanmar) || sharedScript(r)
}

// Script_Extensions includes shared letters, marks and numerals that Go's
// primary Script tables assign to Common or Inherited. These ranges are
// the L/M/N difference between the two properties for the scripts above.
func sharedScript(r rune) bool {
	switch r {
	case 0x3006, 0x303c, 0x3099, 0x309a, 0x30fc, 0xff70, 0xff9e, 0xff9f:
		return true
	}
	return r >= 0x302a && r <= 0x302d || r >= 0x3031 && r <= 0x3035 ||
		r >= 0x3192 && r <= 0x3195 || r >= 0x3220 && r <= 0x3229 ||
		r >= 0x3280 && r <= 0x3289 || r >= 0x1d360 && r <= 0x1d371
}

func spaced(r rune) bool {
	return !unspaced(r) && (unicode.IsLetter(r) || unicode.IsNumber(r) || unicode.IsMark(r))
}

func timedWords(line int, text string, start, span float64) []timedWord {
	fold := cases.Fold()
	var words []timedWord
	for i := 0; i < len(text); {
		left := i
		r, n := utf8.DecodeRuneInString(text[i:])
		i += n
		weight := 2
		switch {
		case unspaced(r) && unicode.IsLetter(r):
			weight = 1
			for i < len(text) {
				c, size := utf8.DecodeRuneInString(text[i:])
				if !unicode.IsMark(c) {
					break
				}
				i += size
			}
		case spaced(r):
			i = wordEnd(text, i)
		default:
			continue
		}
		words = append(words, timedWord{key: fold.String(norm.NFC.String(text[left:i])), line: line, left: left, right: i, weight: weight})
	}
	for j := range words {
		words[j].at = start + span/float64(len(words))*(float64(j)+0.5)
	}
	return words
}

// Normal phrases weigh at least four and have three tokens. Clock anchors
// use a longer phrase, with weights three and two instead of two and one.
func phrase(words []timedWord, anchor bool) (string, int) {
	var b strings.Builder
	weight := 0
	for j, w := range words {
		b.WriteString(w.key)
		b.WriteByte(0)
		weight += w.weight
		if anchor {
			weight++
		}
		if (anchor && weight >= 24) || (!anchor && j >= 2 && weight >= 4) {
			return b.String(), j + 1
		}
	}
	return "", 0
}

type occurrence struct {
	at    float64
	pos   int
	spent bool
}

type phraseIndex map[string][]*occurrence

func indexPhrases(covers [][]timedWord) phraseIndex {
	idx := phraseIndex{}
	base := 1
	for _, line := range covers {
		for i := range line {
			key, n := phrase(line[i:], false)
			if n == 0 {
				break
			}
			idx[key] = append(idx[key], &occurrence{at: line[i].at, pos: base + i})
		}
		base += max(1, len(line))
	}
	for _, items := range idx {
		slices.SortStableFunc(items, func(a, b *occurrence) int { return cmp.Compare(a.at, b.at) })
	}
	return idx
}

func (idx phraseIndex) match(key string, at float64, follows int, taken map[*occurrence]bool) *occurrence {
	items := idx[key]
	start, _ := slices.BinarySearchFunc(items, at-10, func(o *occurrence, t float64) int { return cmp.Compare(o.at, t) })
	var best *occurrence
	for _, o := range items[start:] {
		if o.at > at+10 {
			break
		}
		if o.spent || taken[o] {
			continue
		}
		if o.pos == follows {
			return o
		}
		if best == nil || math.Abs(o.at-at) < math.Abs(best.at-at) {
			best = o
		}
	}
	return best
}

func markRepeats(words []timedWord, idx phraseIndex, clock []clockAnchor) {
	aligned := make([]int, len(words))
	taken := map[*occurrence]bool{}
	matched := map[*occurrence][]timedWord{}
	follows := 0
	for i, w := range words {
		key, n := phrase(words[i:], false)
		if n == 0 {
			break
		}
		o := idx.match(key, w.at+clockShift(clock, w.at), follows, taken)
		follows = 0
		if o == nil {
			continue
		}
		taken[o] = true
		matched[o] = words[i : i+n]
		follows = o.pos + 1
		for j := range n {
			if aligned[i+j] == 0 {
				aligned[i+j] = o.pos + j
			}
		}
	}
	markAligned(words, aligned)
	for o, span := range matched {
		o.spent = !slices.ContainsFunc(span, func(w timedWord) bool { return !w.repeated })
	}
	markKept(words)
}

func markAligned(words []timedWord, aligned []int) {
	// Require six contiguous words (or twelve unspaced letters) in both copies.
	begin, weight := 0, 0
	for i, p := range aligned {
		weight += words[i].weight
		if p != 0 && i+1 < len(words) && aligned[i+1] == p+1 {
			continue
		}
		if p != 0 && weight >= 12 {
			for j := begin; j <= i; j++ {
				words[j].repeated = true
			}
		}
		begin, weight = i+1, 0
	}
}
func markKept(words []timedWord) {
	for i := 0; i < len(words); {
		if words[i].repeated {
			i++
			continue
		}
		j, total := i, 0
		for j < len(words) && !words[j].repeated {
			total += words[j].weight
			j++
		}
		if total >= 5 {
			for k := i; k < j; k++ {
				words[k].kept = true
			}
		}
		i = j
	}
}

func trimRuns(text string, words []timedWord) string {
	var pieces []string
	for i := 0; i < len(words); {
		if !words[i].kept {
			i++
			continue
		}
		left := words[i].left
		for i < len(words) && words[i].kept {
			i++
		}
		right, limit := words[i-1].right, len(text)
		if i < len(words) {
			limit = words[i].left
		}
		for right < limit {
			r, n := utf8.DecodeRuneInString(text[right:])
			if unicode.IsSpace(r) || unicode.In(r, unicode.Ps, unicode.Pi) {
				break
			}
			right += n
		}
		pieces = append(pieces, text[left:right])
	}
	return strings.Join(pieces, " … ")
}

func batchScope(scope string) bool {
	return strings.HasPrefix(scope, "final:batch:") && !strings.HasPrefix(scope, "final:batch:conversation:")
}

func batchSync(m row, mixed bool) bool {
	owner := str(m["record_lane_owner"])
	if owner == "batch_live_v1" || owner == "batch_sync_v1" || present(m["server_batch_only"]) || m["server_batch_audio_start"] != nil {
		return false
	}
	rev, valid := m["sync_content_revision"].(int64)
	live := m["sync_live_target"]
	return live == false || valid && rev > 0 && !present(live) || present(live) && mixed
}

type timedLine struct {
	index       int
	start, end  float64
	text, scope string
}

func captureLines(raw []any) []timedLine {
	var lines []timedLine
	for i, item := range raw {
		seg := object(item)
		text := str(seg["text"])
		if text == "" || str(seg["start"]) != "" || str(seg["end"]) != "" {
			continue
		}
		start, e1 := measure(seg["start"])
		end, e2 := measure(seg["end"])
		if e1 != nil || e2 != nil {
			continue
		}
		// datetime + timedelta in the reader rounds each endpoint to microseconds.
		start = math.RoundToEven(start*1e6) / 1e6
		end = math.RoundToEven(max(start, end)*1e6) / 1e6
		lines = append(lines, timedLine{i, start, end, text, str(seg["speaker_id_scope"])})
	}
	slices.SortStableFunc(lines, func(a, b timedLine) int { return cmp.Compare(a.start, b.start) })
	return lines
}

func splitStreams(m row, origin float64) ([][]timedWord, [][]timedWord) {
	raw := array(m["transcript_segments"])
	possible, live, mixed := scopeKinds(raw)
	if !possible || !live {
		return nil, nil
	}
	batch := batchSync(m, mixed)
	var covers, streams [][]timedWord
	var last float64
	for _, line := range captureLines(raw) {
		words := timedWords(line.index, line.text, origin+line.start, line.end-line.start)
		if strings.HasPrefix(line.scope, "sync:") || batch && batchScope(line.scope) {
			if len(streams) == 0 || line.start-last > 3 {
				streams = append(streams, nil)
			}
			j := len(streams) - 1
			streams[j] = append(streams[j], words...)
			last = line.end
		} else if !strings.HasPrefix(line.scope, "legacy-conversation:") {
			covers = append(covers, words)
		}
	}
	return covers, streams
}

// asServed records only altered lines. An empty replacement hides the line.
// Keep original indexes for legacy ids, even after another line disappears.
func asServed(m row, origin float64) map[int]string {
	switch m["started_at"].(type) {
	case string, time.Time:
	default:
		return nil
	}
	covers, streams := splitStreams(m, origin)
	if len(covers) == 0 || len(streams) == 0 {
		return nil
	}
	raw := array(m["transcript_segments"])
	idx := indexPhrases(covers)
	clock := clockAnchors(covers, streams)
	shown := map[int]string{}
	for _, stream := range streams {
		markRepeats(stream, idx, clock)
		for len(stream) > 0 {
			i := stream[0].line
			n := 1
			for n < len(stream) && stream[n].line == i {
				n++
			}
			if slices.ContainsFunc(stream[:n], func(w timedWord) bool { return w.repeated }) {
				shown[i] = trimRuns(str(object(raw[i])["text"]), stream[:n])
			}
			stream = stream[n:]
		}
	}
	return shown
}

func wordEnd(text string, i int) int {
	for i < len(text) {
		c, size := utf8.DecodeRuneInString(text[i:])
		if c == '\'' || c == '’' {
			next, _ := utf8.DecodeRuneInString(text[i+size:])
			if !spaced(next) {
				break
			}
		} else if !spaced(c) {
			break
		}
		i += size
	}
	return i
}

func scopeKinds(raw []any) (possible, live, mixed bool) {
	for i := range raw {
		s := str(object(raw[i])["speaker_id_scope"])
		if !batchScope(s) {
			mixed = true
		}
		if batchScope(s) || strings.HasPrefix(s, "sync:") {
			possible = true
		} else if !strings.HasPrefix(s, "legacy-conversation:") {
			live = true
		}
	}
	return possible, live, mixed
}
