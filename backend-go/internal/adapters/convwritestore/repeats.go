package convwritestore

import (
	"cmp"
	"maps"
	"math"
	"slices"
	"sort"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

// asServed is sync_repeats.as_served for one legacy conversation. Projection only:
// keep the recorded ids, order and timestamps even when a sync copy is trimmed.
func asServed(data row) {
	segments := list(data["transcript_segments"])
	if len(segments) < 2 || truthy(data["v3_derived"]) || stamp(data["started_at"]).IsZero() {
		return
	}
	syncLines, cover := splitLines(data, segments)
	if len(cover) == 0 || len(syncLines) == 0 {
		return
	}
	earlier := func(a, b speechLine) int { return cmp.Compare(a.start, b.start) }
	slices.SortStableFunc(syncLines, earlier)
	slices.SortStableFunc(cover, earlier)
	var streams [][]spokenWord
	for i, line := range syncLines {
		if i == 0 || line.start-syncLines[i-1].end > 3 {
			streams = append(streams, nil)
		}
		last := len(streams) - 1
		streams[last] = append(streams[last], line.words()...)
	}
	idx := indexSpeech(cover)
	anchors := idx.offsets(streams)
	changes := map[int]string{}
	for _, words := range streams {
		idx.mark(words, anchors)
		trimCopies(words, changes)
	}
	if len(changes) == 0 {
		return
	}
	shown := make([]any, 0, len(segments))
	for i, v := range segments {
		if text, ok := changes[i]; ok {
			if text == "" {
				continue
			}
			updated := maps.Clone(obj(v))
			updated["text"] = text
			v = updated
		}
		shown = append(shown, v)
	}
	data["transcript_segments"] = shown
}

func numeric(v any) bool {
	switch v.(type) {
	case int64, float64, int:
		return true
	}
	return false
}

func batchUnit(scope string) bool {
	return strings.HasPrefix(scope, "final:batch:") && !strings.HasPrefix(scope, "final:batch:conversation:")
}

func batchCopy(data row, segments []any) bool {
	owner := str(data["record_lane_owner"])
	if owner == "batch_live_v1" || owner == "batch_sync_v1" || truthy(data["server_batch_only"]) || data["server_batch_audio_start"] != nil {
		return false
	}
	revision, isInt := data["sync_content_revision"].(int64)
	if !truthy(data["sync_live_target"]) {
		return data["sync_live_target"] == false || isInt && revision > 0
	}
	return slices.ContainsFunc(segments, func(v any) bool { return !batchUnit(str(obj(v)["speaker_id_scope"])) })
}

type speechLine struct {
	id         int
	start, end float64
	text       string
}
type spokenWord struct {
	line                int
	text, token         string
	left, right, weight int
	at                  float64
	repeated, keep      bool
}

func unspaced(r rune) bool {
	return unicode.IsOneOf([]*unicode.RangeTable{unicode.Han, unicode.Hiragana, unicode.Katakana, unicode.Hangul, unicode.Thai, unicode.Lao, unicode.Khmer, unicode.Myanmar}, r) || r == 'ー'
}

func spaced(r rune) bool {
	return (unicode.IsLetter(r) || unicode.IsMark(r) || unicode.IsNumber(r)) && !unspaced(r)
}

func (l speechLine) words() []spokenWord {
	var words []spokenWord
	fold := cases.Fold()
	for i := 0; i < len(l.text); {
		start := i
		r, n := utf8.DecodeRuneInString(l.text[i:])
		i += n
		weight := 2
		switch {
		case unicode.IsLetter(r) && unspaced(r):
			weight = 1
			for i < len(l.text) {
				next, size := utf8.DecodeRuneInString(l.text[i:])
				if !unicode.IsMark(next) {
					break
				}
				i += size
			}
		case spaced(r):
			i = wordEnd(l.text, i)
		default:
			continue
		}
		token := fold.String(norm.NFC.String(l.text[start:i]))
		words = append(words, spokenWord{line: l.id, text: l.text, token: token, left: start, right: i, weight: weight})
	}
	for i := range words {
		words[i].at = l.start + (l.end-l.start)/float64(len(words))*(float64(i)+0.5)
	}
	return words
}

// Ordinary matches need three tokens weighing at least four. Clock anchors
// need eight weighing 24, with one extra point per token (sync_offset).
func phrase(words []spokenWord, i int, anchor bool) (string, int) {
	size, target, extra := 3, 4, 0
	if anchor {
		size, target, extra = 8, 24, 1
	}
	var b strings.Builder
	for j := i; j < len(words); j++ {
		b.WriteString(words[j].token)
		b.WriteByte(0)
		target -= words[j].weight + extra
		if j-i+1 >= size && target <= 0 {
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
type speechIndex struct {
	phrases map[string][]*occurrence
	anchors map[string][]float64
}

func indexSpeech(lines []speechLine) speechIndex {
	idx := speechIndex{map[string][]*occurrence{}, map[string][]float64{}}
	offset := 1
	for _, l := range lines {
		words := l.words()
		for i, w := range words {
			if key, _ := phrase(words, i, false); key != "" {
				idx.phrases[key] = append(idx.phrases[key], &occurrence{at: w.at, pos: offset + i})
			}
			if key, _ := phrase(words, i, true); key != "" {
				idx.anchors[key] = append(idx.anchors[key], w.at)
			}
		}
		offset += max(1, len(words))
	}
	for _, v := range idx.phrases {
		slices.SortStableFunc(v, func(a, b *occurrence) int { return cmp.Compare(a.at, b.at) })
	}
	for _, v := range idx.anchors {
		slices.Sort(v)
	}
	return idx
}

func (idx speechIndex) match(key string, at float64, follows int, taken map[*occurrence]bool) *occurrence {
	items := idx.phrases[key]
	start := sort.Search(len(items), func(i int) bool { return items[i].at >= at-10 })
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

func (idx speechIndex) mark(words []spokenWord, anchors offsets) {
	aligned := make([]int, len(words))
	taken := map[*occurrence]bool{}
	type match struct {
		start, end int
		o          *occurrence
	}
	var matches []match
	follows := 0
	for i, w := range words {
		key, end := phrase(words, i, false)
		if key == "" {
			break
		}
		found := idx.match(key, w.at+anchors.shift(w.at), follows, taken)
		follows = 0
		if found == nil {
			continue
		}
		follows = found.pos + 1
		taken[found] = true
		matches = append(matches, match{i, end, found})
		for j := i; j < end; j++ {
			if aligned[j] == 0 {
				aligned[j] = found.pos + j - i
			}
		}
	}
	for i := 0; i < len(words); {
		end, weight := i+1, words[i].weight
		for aligned[i] != 0 && end < len(words) && aligned[end] == aligned[end-1]+1 {
			weight += words[end].weight
			end++
		}
		if weight >= 12 {
			for j := i; j < end; j++ {
				words[j].repeated = true
			}
		}
		i = end
	}
	for _, m := range matches {
		m.o.spent = !slices.ContainsFunc(words[m.start:m.end], func(w spokenWord) bool { return !w.repeated })
	}
}

func trimCopies(words []spokenWord, changes map[int]string) {
	if !slices.ContainsFunc(words, func(w spokenWord) bool { return w.repeated }) {
		return
	}
	for i := 0; i < len(words); {
		if words[i].repeated {
			i++
			continue
		}
		end, weight := i, 0
		for end < len(words) && !words[end].repeated {
			weight += words[end].weight
			end++
		}
		if weight >= 5 {
			for j := i; j < end; j++ {
				words[j].keep = true
			}
		}
		i = end
	}
	for len(words) > 0 {
		n := 1
		for n < len(words) && words[n].line == words[0].line {
			n++
		}
		if slices.ContainsFunc(words[:n], func(w spokenWord) bool { return w.repeated }) {
			changes[words[0].line] = trimLine(words[:n])
		}
		words = words[n:]
	}
}

func trimLine(words []spokenWord) string {
	var pieces []string
	text := words[0].text
	for i := 0; i < len(words); {
		if !words[i].keep {
			i++
			continue
		}
		left := words[i].left
		for i < len(words) && words[i].keep {
			i++
		}
		right, limit := words[i-1].right, len(text)
		if i < len(words) {
			limit = words[i].left
		}
		for right < limit {
			r, n := utf8.DecodeRuneInString(text[right:])
			if unicode.IsSpace(r) || unicode.Is(unicode.Ps, r) || unicode.Is(unicode.Pi, r) {
				break
			}
			right += n
		}
		pieces = append(pieces, text[left:right])
	}
	return strings.Join(pieces, " … ")
}

func splitLines(data row, segments []any) ([]speechLine, []speechLine) {
	var syncLines, cover []speechLine
	hasCopy := false
	for _, v := range segments {
		scope := str(obj(v)["speaker_id_scope"])
		if strings.HasPrefix(scope, "sync:") || batchUnit(scope) {
			hasCopy = true
			break
		}
	}
	if !hasCopy {
		return nil, nil
	}
	batch := batchCopy(data, segments)
	for i, v := range segments {
		seg := obj(v)
		scope, text := str(seg["speaker_id_scope"]), str(seg["text"])
		if text == "" || strings.HasPrefix(scope, "legacy-conversation:") || !numeric(seg["start"]) || !numeric(seg["end"]) {
			continue
		}
		start := number(seg["start"])
		line := speechLine{i, start, max(start, number(seg["end"])), text}
		if strings.HasPrefix(scope, "sync:") || batch && batchUnit(scope) {
			syncLines = append(syncLines, line)
		} else {
			cover = append(cover, line)
		}
	}
	return syncLines, cover
}

func wordEnd(text string, i int) int {
	for i < len(text) {
		next, size := utf8.DecodeRuneInString(text[i:])
		if next == '\'' || next == '’' {
			following, _ := utf8.DecodeRuneInString(text[i+size:])
			if !spaced(following) {
				break
			}
		} else if !spaced(next) {
			break
		}
		i += size
	}
	return i
}
