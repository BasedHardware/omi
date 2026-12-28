package conversationviews

import (
	"regexp"
	"slices"
	"sort"
	"strings"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

func literalMatch(card mcpDoc, segs []mcpDoc, query string) mcpDoc {
	hits, more := mcpSnippets(segs, query, 400)
	if len(hits) == 0 {
		return nil
	}
	summary := mcpValue[mcpDoc](card["structured"])
	return mcpDoc{"conversation": mcpDoc{"id": card["id"], "title": summary["title"], "created_at": card["created_at"], "started_at": card["started_at"], "finished_at": card["finished_at"]}, "hits": hits, "more_hits": more}
}

var speechWords = regexp.MustCompile(`[\pL\pN]+`)

func foldSpeech(text string) string {
	return cases.Fold().String(norm.NFKC.String(text))
}

// Match the phrase first, otherwise require every term, with single
// characters matching only whole words ("plan B").
func speechMatches(text, phrase string, terms []string) bool {
	if phrase != "" && strings.Contains(text, phrase) {
		return true
	}
	long := false
	var words []string
	for _, term := range terms {
		if utf8.RuneCountInString(term) == 1 {
			if words == nil {
				words = speechWords.FindAllString(text, -1)
			}
			if !slices.Contains(words, term) {
				return false
			}
		} else {
			if !strings.Contains(text, term) {
				return false
			}
			long = true
		}
	}
	return long
}

type speechOccurrence struct{ start, end, term int }

// Use the shortest span containing every long term. Python limits the
// candidate list to 64 occurrences per term, including overlaps.
func speechSpan(text, phrase string, terms []string) (int, int) {
	if before, _, found := strings.Cut(text, phrase); found {
		return utf8.RuneCountInString(before), 0
	}
	hits, need := speechOccurrences(text, terms)
	slices.SortStableFunc(hits, func(a, b speechOccurrence) int { return a.start - b.start })
	left, best, width := 0, 0, len(text)+1
	counts := map[int]int{}
	for right, h := range hits {
		counts[h.term]++
		for len(counts) == need {
			end := h.end
			for _, hit := range hits[left:right] {
				end = max(end, hit.end)
			}
			first := hits[left]
			if end-first.start < width {
				best, width = first.start, end-first.start
			}
			counts[first.term]--
			if counts[first.term] == 0 {
				delete(counts, first.term)
			}
			left++
		}
	}
	return best, width
}

func speechExcerpt(text, prefix, phrase string, terms []string, width int) string {
	folded := foldSpeech(text)
	if !speechMatches(folded, phrase, terms) {
		return ""
	}
	line := []rune(prefix + text)
	if len(line) <= width {
		return string(line)
	}
	width -= 6
	at, span := speechSpan(folded, phrase, terms)
	lead := min(width/3, max(0, width-span))
	// A case fold can change length. Locate the window in the original text.
	offset := utf8.RuneCountInString(prefix)
	raw := line[offset:]
	left := sort.Search(len(raw), func(i int) bool { return utf8.RuneCountInString(foldSpeech(string(raw[:i]))) >= at })
	start := max(0, offset+left-lead)
	end := min(len(line), start+width)
	if !speechMatches(foldSpeech(string(line[min(end, max(start, offset)):end])), phrase, terms) {
		return ""
	}
	result := string(line[start:end])
	if start > 0 {
		result = "..." + result
	}
	if end < len(line) {
		result += "..."
	}
	return result
}

func mcpSnippets(segs []mcpDoc, query string, width int) ([]mcpDoc, bool) {
	hits := []mcpDoc{}
	speakers := snippetSpeakers(segs)
	needle := foldSpeech(strings.TrimSpace(query))
	terms := speechWords.FindAllString(needle, -1)
	positions := map[string]int{}
	for i, seg := range segs {
		if id, ok := seg["id"].(string); ok {
			positions[id] = i
		}
	}
	for i, seg := range segs {
		text := strings.TrimSpace(mcpValue[string](seg["text"]))
		excerpt := speechExcerpt(text, speakers[i].label+": ", needle, terms, width)
		if excerpt == "" {
			continue
		}
		if len(hits) == 5 {
			return hits, true
		}
		hit := mcpDoc{"text": excerpt, "segment_index": i, "segment_id": seg["id"], "speaker_key": speakers[i].key, "speaker_label": speakers[i].label, "start": nil, "end": nil}
		if id, ok := seg["id"].(string); ok {
			hit["segment_index"] = positions[id]
		}
		for _, k := range []string{"start", "end"} {
			if n, ok := mcpSeconds(seg[k]); ok {
				hit[k] = max(0, n)
			}
		}
		hits = append(hits, hit)
	}
	return hits, false
}

func speechOccurrences(text string, terms []string) ([]speechOccurrence, int) {
	seen := map[string]bool{}
	var hits []speechOccurrence
	for i, term := range terms {
		size := utf8.RuneCountInString(term)
		if size < 2 || seen[term] {
			continue
		}
		seen[term] = true
		offset := 0
		for range 64 {
			pos := strings.Index(text[offset:], term)
			if pos < 0 {
				break
			}
			pos += offset
			start := utf8.RuneCountInString(text[:pos])
			hits = append(hits, speechOccurrence{start, start + size, i})
			_, step := utf8.DecodeRuneInString(text[pos:])
			offset = pos + step
		}
	}
	return hits, len(seen)
}
