package pushdfcm

import (
	"regexp"
	"strings"
	"unicode"
)

// PlainText is backend/utils/notification_text.py's to_plain_text: it flattens markdown in
// a notification body to what the OS should display. The steps, their order and their
// regular expressions are Python's. RE2 has no backreferences or lookarounds, so the rule
// and emphasis steps are written out by hand with Python's backtracking order; every other
// step is the Python expression with \s spelled as Python's Unicode whitespace.
// golden.json holds Python's output for 4050 inputs.
func PlainText(body string) string {
	if body == "" {
		return body
	}
	text := fenceRE.ReplaceAllString(body, "")
	text = imageRE.ReplaceAllString(text, "${1}")
	text = linkRE.ReplaceAllString(text, "${1}")
	text = horizontalRuleRE.ReplaceAllString(text, "")
	text = headingRE.ReplaceAllString(text, "")
	text = blockquoteRE.ReplaceAllString(text, "")
	text = bulletRE.ReplaceAllString(text, "${1}• ")
	text = inlineCodeRE.ReplaceAllString(text, "${1}")
	text = emphasis(text, '*', false)
	text = emphasis(text, '_', true)
	text = strikethroughRE.ReplaceAllString(text, "${1}")
	text = blankLinesRE.ReplaceAllString(text, "\n\n")
	return strings.TrimFunc(text, pySpace)
}

// ws is the character class of Python's \s for str patterns: str.isspace().
const ws = `\t\n\v\f\r \x{1c}-\x{1f}\x{85}\x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}`

const (
	sp      = `[` + ws + `]`
	nonSp   = `[^` + ws + `]`
	linkTgt = `\((?:[^()` + ws + `]|\([^()]*\))*(?:` + sp + `+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\)`
)

var (
	fenceRE      = regexp.MustCompile("(?m)^" + sp + "*`{3,}[^`\n]*$")
	imageRE      = regexp.MustCompile(`!\[([^\]]*)\]` + linkTgt)
	linkRE       = regexp.MustCompile(`\[([^\]]*)\]` + linkTgt)
	headingRE    = regexp.MustCompile(`(?m)^` + sp + `{0,3}#{1,6}` + sp + `+`)
	blockquoteRE = regexp.MustCompile(`(?m)^` + sp + `{0,3}>` + sp + `?`)
	// Python: ^\s{0,3}([-*_])\s*(?:\1\s*){2,}$ — the backreference is one of three characters.
	horizontalRuleRE = regexp.MustCompile(`(?m)^` + sp + `{0,3}(?:-` + sp + `*(?:-` + sp + `*){2,}|\*` + sp +
		`*(?:\*` + sp + `*){2,}|_` + sp + `*(?:_` + sp + `*){2,})$`)
	bulletRE        = regexp.MustCompile(`(?m)^(` + sp + `*)[-*+]` + sp + `+`)
	inlineCodeRE    = regexp.MustCompile("`+([^`]+)`+")
	strikethroughRE = regexp.MustCompile(`(?s)~~(` + nonSp + `.*?` + nonSp + `|` + nonSp + `)~~`)
	blankLinesRE    = regexp.MustCompile(`\n{3,}`)
)

// pySpace is str.isspace(): Go's unicode.IsSpace plus the four ASCII separators.
func pySpace(r rune) bool { return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f }

// pyWord is Python's \w for str patterns: alphanumeric or underscore.
func pyWord(r rune) bool { return r == '_' || unicode.IsLetter(r) || unicode.IsNumber(r) }

// emphasis is re.sub(r'(D{1,3})(\S.*?\S|\S)\1', r'\2', text, flags=DOTALL) for the delimiter
// D. word adds the underscore form's guards: (?<![\w\\]) before and (?![\w]) after. It tries
// the same alternatives in the same order as Python's backtracking engine: the longest
// delimiter run first, then the shortest content.
func emphasis(text string, delim rune, word bool) string {
	runes := []rune(text)
	var out strings.Builder
	last := 0
	for start := 0; start < len(runes); {
		end, inner, ok := emphasisAt(runes, start, delim, word)
		if !ok {
			start++
			continue
		}
		out.WriteString(string(runes[last:start]))
		out.WriteString(string(runes[inner[0]:inner[1]]))
		last, start = end, end
	}
	if last == 0 {
		return text
	}
	out.WriteString(string(runes[last:]))
	return out.String()
}

func emphasisAt(runes []rune, start int, delim rune, word bool) (int, [2]int, bool) {
	if word && start > 0 && (pyWord(runes[start-1]) || runes[start-1] == '\\') {
		return 0, [2]int{}, false
	}
	run := 0
	for run < 3 && start+run < len(runes) && runes[start+run] == delim {
		run++
	}
	for n := run; n >= 1; n-- {
		if end, inner, ok := emphasisBody(runes, start+n, n, delim, word); ok {
			return end, inner, true
		}
	}
	return 0, [2]int{}, false
}

// emphasisBody matches (\S.*?\S|\S) then n delimiters from content: the last content
// character moves right one at a time, then the single-character alternative.
func emphasisBody(runes []rune, content, n int, delim rune, word bool) (int, [2]int, bool) {
	if content >= len(runes) || pySpace(runes[content]) {
		return 0, [2]int{}, false
	}
	for last := content + 1; last < len(runes); last++ {
		if pySpace(runes[last]) {
			continue
		}
		if end, ok := emphasisClose(runes, last+1, n, delim, word); ok {
			return end, [2]int{content, last + 1}, true
		}
	}
	if end, ok := emphasisClose(runes, content+1, n, delim, word); ok {
		return end, [2]int{content, content + 1}, true
	}
	return 0, [2]int{}, false
}

// emphasisClose matches n delimiters at at, then the word form's (?![\w]).
func emphasisClose(runes []rune, at, n int, delim rune, word bool) (int, bool) {
	for i := range n {
		if at+i >= len(runes) || runes[at+i] != delim {
			return 0, false
		}
	}
	end := at + n
	if word && end < len(runes) && pyWord(runes[end]) {
		return 0, false
	}
	return end, true
}
