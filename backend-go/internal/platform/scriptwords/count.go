// Package scriptwords counts words in any language, as Python's
// utils.conversations.v3.word_floor does: each letter of a script written
// without spaces is one, and so is each spaced word.
package scriptwords

import (
	"strings"
	"unicode"

	"golang.org/x/text/unicode/norm"
)

// scriptLetter reports a letter of an unspaced script. The listed marks (such
// as the Japanese long vowel) belong to those scripts, but Unicode files them
// under Common because several scripts share them.
func scriptLetter(r rune) bool {
	switch {
	case r < 0x0E00:
		return false
	case r == 0x3006, r >= 0x3031 && r <= 0x3035, r == 0x303C, r == 0x30FC, r == 0xFF70, r == 0xFF9E, r == 0xFF9F:
		return true
	}
	return unicode.IsLetter(r) && unicode.In(r, unicode.Han, unicode.Hiragana, unicode.Katakana, unicode.Hangul,
		unicode.Thai, unicode.Lao, unicode.Khmer, unicode.Myanmar, unicode.Tibetan)
}

// unspaced reports whether the text holds a letter of an unspaced script.
func unspaced(text string) bool { return strings.ContainsFunc(text, scriptLetter) }

// Count is the number of unspaced-script letters plus the spaced words around them.
func Count(text string) int {
	tokens := strings.Fields(text)
	if !unspaced(text) {
		return len(tokens)
	}
	count := 0
	for _, token := range tokens {
		token = norm.NFC.String(token)
		if !unspaced(token) {
			count++
			continue
		}
		inWord := false
		for _, r := range token {
			switch {
			case scriptLetter(r):
				count++
				inWord = false
			case !inWord && (unicode.IsLetter(r) || unicode.IsNumber(r)):
				count++
				inWord = true
			}
		}
	}
	return count
}

// minStretchLetters is Python's MIN_STRETCH_LETTERS: fewer are a greeting.
const minStretchLetters = 10

// Speech is one utterance of a recording.
type Speech struct {
	Language, Text string
	Duration       float64
}

// MainLanguage is the language whose unspaced-script speech is over half of
// the recording's speech time, or "". Python's main_unspaced_language decides
// the same.
func MainLanguage(spoken []Speech) string {
	total := 0.0
	letters, times := make(map[string]int), make(map[string]float64)
	for _, utt := range spoken {
		total += utt.Duration
		if utt.Language == "" || !unspaced(utt.Text) {
			continue
		}
		times[utt.Language] += utt.Duration
		for _, r := range norm.NFC.String(utt.Text) {
			if scriptLetter(r) {
				letters[utt.Language]++
			}
		}
	}
	for language, time := range times {
		if letters[language] >= minStretchLetters && 2*time > total {
			return language
		}
	}
	return ""
}
