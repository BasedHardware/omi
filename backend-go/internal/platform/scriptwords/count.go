// Package scriptwords counts words in any language, as Python's
// utils.conversations.v3.word_floor does: each letter of a script written
// without spaces is one, and so is each spaced word.
package scriptwords

import (
	"strings"
	"unicode"

	"golang.org/x/text/unicode/norm"
)

var unspaced = []*unicode.RangeTable{
	unicode.Han, unicode.Hiragana, unicode.Katakana, unicode.Hangul,
	unicode.Thai, unicode.Lao, unicode.Khmer, unicode.Myanmar, unicode.Tibetan,
}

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
	return unicode.IsLetter(r) && unicode.In(r, unspaced...)
}

// Unspaced reports whether the text holds a letter of an unspaced script.
func Unspaced(text string) bool { return strings.ContainsFunc(text, scriptLetter) }

// Count is the number of unspaced-script letters plus the spaced words around them.
func Count(text string) int {
	tokens := strings.Fields(text)
	if !Unspaced(text) {
		return len(tokens)
	}
	count := 0
	for _, token := range tokens {
		token = norm.NFC.String(token)
		if !Unspaced(token) {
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
