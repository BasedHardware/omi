package convwritestore

import (
	"cmp"
	"regexp"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

var token = regexp.MustCompile(`[\pL\pN]+`)

func folded(text string) string { return cases.Fold().String(norm.NFKC.String(text)) }

func containsTerms(hay, phrase string, terms []string) bool {
	if strings.Contains(hay, phrase) {
		return true
	}
	long := false
	var words []string
	for _, term := range terms {
		if utf8.RuneCountInString(term) > 1 {
			if !strings.Contains(hay, term) {
				return false
			}
			long = true
		} else {
			if words == nil {
				words = token.FindAllString(hay, -1)
			}
			if !slices.Contains(words, term) {
				return false
			}
		}
	}
	return long
}

func (card transcript) snippets(phrase string) []map[string]any {
	out := []map[string]any{}
	phrase = folded(phrase)
	terms := token.FindAllString(phrase, -1)
	labels := card.labels(nil)
	for i := 0; i < len(card.Turns) && len(out) < 3; i++ {
		hit := card.Turns[i]
		if !containsTerms(folded(hit.Text), phrase, terms) {
			continue
		}
		var lines []string
		for _, t := range card.Turns[max(0, i-1):min(len(card.Turns), i+2)] {
			if line := strings.TrimSpace(t.Text); line != "" {
				lines = append(lines, cmp.Or(t.name(nil), labels[t.voice()])+": "+line)
			}
		}
		text := strings.Join(lines, "\n")
		if utf8.RuneCountInString(text) > 2000 {
			text = strings.TrimRightFunc(string([]rune(text)[:1997]), unicode.IsSpace) + "..."
		}
		out = append(out, map[string]any{"text": text, "segment_id": hit.ID, "start": hit.Start, "end": hit.End, "start_ms": int64(hit.Start * 1000), "end_ms": int64(hit.End * 1000), "speaker_id": nil})
		i++
	}
	return out
}
