// Package rules holds every decision of the updates unit as a pure function: which firmware
// or desktop release a caller is offered, whether a cached release list may be served, and
// how a channel pointer may move. Nothing here reads a clock, a store or the network.
//
// The Python routes these replace parse release metadata with str methods and regular
// expressions. The helpers in this file reproduce the exact character classes those use, so
// a release body is read the same way by both runtimes.
package rules

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

// pySpace reports whether Python's str.isspace is true for r. It is unicode.IsSpace plus the
// four information separators U+001C to U+001F.
func pySpace(r rune) bool {
	return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
}

// trimPy is str.strip() with no argument.
func trimPy(s string) string { return strings.TrimFunc(s, pySpace) }

// lineBreak reports whether str.splitlines breaks a line at r.
func lineBreak(r rune) bool {
	switch r {
	case '\n', '\r', '\v', '\f', 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029:
		return true
	}
	return false
}

// splitLinesPy is str.splitlines(): "\r\n" is one break and a trailing break adds no empty
// last line.
func splitLinesPy(s string) []string {
	var lines []string
	start := 0
	for i := 0; i < len(s); {
		r, size := rune(s[i]), 1
		if r >= 0x80 {
			r, size = decodeRune(s[i:])
		}
		if !lineBreak(r) {
			i += size
			continue
		}
		lines = append(lines, s[start:i])
		i += size
		if r == '\r' && i < len(s) && s[i] == '\n' {
			i++
		}
		start = i
	}
	if start < len(s) {
		lines = append(lines, s[start:])
	}
	return lines
}

func decodeRune(s string) (rune, int) { return utf8.DecodeRuneInString(s) }

// wordRune reports whether r is a regular-expression word character (\w) in Python.
func wordRune(r rune) bool {
	return r == '_' || unicode.IsLetter(r) || unicode.IsDigit(r) || unicode.Is(unicode.Nl, r) || unicode.Is(unicode.No, r)
}

// cutPrefixFold removes prefix from the front of s, comparing as a case-insensitive regular
// expression does (simple case folding, so "V" matches "v").
func cutPrefixFold(s, prefix string) (string, bool) {
	rest := s
	for _, want := range prefix {
		got, size := firstRune(rest)
		if size == 0 || !strings.EqualFold(string(got), string(want)) {
			return s, false
		}
		rest = rest[size:]
	}
	return rest, true
}

func firstRune(s string) (rune, int) {
	if s == "" {
		return 0, 0
	}
	return decodeRune(s)
}

// asciiDigits returns how many leading bytes of s are ASCII digits.
func asciiDigits(s string) int {
	n := 0
	for n < len(s) && s[n] >= '0' && s[n] <= '9' {
		n++
	}
	return n
}

// hexLower reports whether s is exactly n lowercase hexadecimal digits.
func hexLower(s string, n int) bool {
	if len(s) != n {
		return false
	}
	for i := range len(s) {
		c := s[i]
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') {
			return false
		}
	}
	return true
}

// dropFinalNewline removes one trailing "\n", which a Python "$" anchor tolerates.
func dropFinalNewline(s string) string { return strings.TrimSuffix(s, "\n") }
