package rules

import (
	"strings"
	"unicode/utf8"
)

// assignJoin renders two neighbouring words of one segment. Chinese and Japanese put no space between
// words, and Cohere times each of their characters on its own. Every other boundary keeps its space,
// Hangul and a change between CJK and Latin text included.
func assignJoin(left, right string) string {
	before, _ := utf8.DecodeLastRuneInString(left)
	after, _ := utf8.DecodeRuneInString(right)
	// A run of shared marks belongs to the CJK text before it.
	lead, _ := utf8.DecodeLastRuneInString(strings.TrimRightFunc(left, assignSharedMark))
	if assignCJK(lead) && (assignCJK(after) || assignSharedMark(after)) || assignSharedMark(before) && assignCJK(after) {
		return left + right
	}
	return left + " " + right
}

// assignCJK covers kana, Han and their own punctuation by code point range, so that Python can use the same
// list. Hangul lies outside every range.
func assignCJK(r rune) bool {
	for _, span := range [...][2]rune{
		{0x2E80, 0x2FDF},   // Han radicals
		{0x3000, 0x30FF},   // CJK punctuation, hiragana, katakana
		{0x31F0, 0x31FF},   // katakana extensions
		{0x3400, 0x4DBF},   // Han extension A
		{0x4E00, 0x9FFF},   // Han
		{0xF900, 0xFAFF},   // Han compatibility
		{0xFE00, 0xFE0F},   // variation selectors
		{0xFE30, 0xFE4F},   // vertical punctuation
		{0xFF01, 0xFF9F},   // fullwidth forms, halfwidth katakana
		{0x20000, 0x323AF}, // Han extensions B to H
		{0xE0100, 0xE01EF}, // Han variation selectors
	} {
		if r >= span[0] && r <= span[1] {
			return true
		}
	}
	return false
}

// assignSharedMark is punctuation that Chinese shares with Latin text. It attaches only next to CJK text.
func assignSharedMark(r rune) bool {
	switch r {
	case '·', '—', '‘', '’', '“', '”', '…':
		return true
	}
	return false
}
