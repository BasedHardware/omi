package rowvisible

// Ports of utils/conversations/home_titles.py (untitled_pending, notes_pending) and
// utils/summary_quality.py (valid_title, safe_body and their patterns), with the Python
// string semantics they rely on.

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

func untitledPending(structured any) bool {
	var title any
	if m, ok := structured.(map[string]any); ok {
		title = m["title"]
	}
	return !strNonBlank(title) || notesPending(structured)
}

func notesPending(structured any) bool {
	m, ok := structured.(map[string]any)
	if !ok {
		return true
	}
	if validTitle(m["title"]) != "" {
		return false
	}
	if safeBodyNonBlank(m["overview"]) || safeBodyNonBlank(m["gist"]) {
		return false
	}
	if sections, ok := m["sections"].([]any); ok {
		for _, s := range sections {
			if section, ok := s.(map[string]any); ok && safeBodyNonBlank(section["body_markdown"]) {
				return false
			}
		}
	}
	return !truthy(m["action_items"]) && !truthy(m["events"])
}

// pySpace is Python's str.isspace() set, which re's \s and str.strip() use (Python 3.11).
const pySpace = `\t\n\v\f\r\x{1c}-\x{1f} \x{85}\x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}`

// Python's \b is Unicode-aware; Go's is ASCII. Each \b in the oracle's patterns sits beside a
// letter, so it becomes a consumed non-word character or a text edge. That is exact for a
// yes-or-no search. Python's \w is letters, numbers and _ (checked over every code point).
const (
	wordEdgeBefore = `(?:^|[^\p{L}\p{N}_])`
	wordEdgeAfter  = `(?:$|[^\p{L}\p{N}_])`
)

var (
	mechanics = regexp.MustCompile(`(?i)` + wordEdgeBefore + `(?:` +
		`missing from (?:the )?transcript(?:[.!?]|$)|` +
		`(?:not|never) (?:in|captured in|present in) (?:the )?transcript(?:[.!?]|$)|` +
		`^(?:(?:the |this |our )?transcript (?:is |was |remains )?` +
		`(?:missing|unavailable|incomplete|empty)|missing transcript)[.!]?$|` +
		`^(?:this |the |our )?(?:audio|capture|recording|transcription) ` +
		`(?:is |was |remains )?(?:missing|unavailable|pending|incomplete)[.!]?$|` +
		`(?:audio gaps?|pipeline failures?) (?:prevent|preclude) (?:a |the )?(?:recap|summary|notes)` + wordEdgeAfter + `|` +
		`^(?:still|awaiting|pending|finishing) (?:processing|transcription) (?:the |this |our )?` +
		`(?:recording|capture|audio|transcript)[.!]?$|` +
		`(?:no|insufficient|without) (?:usable )?(?:transcript|audio|recording) (?:evidence |content )?` +
		`(?:is available|to (?:summarize|recap)|for (?:a |the )?(?:summary|recap)))`)
	metaNarration = regexp.MustCompile(`(?i)` + wordEdgeBefore +
		`(?:(?:a |the )?(?:speaker discusses|conversation covers)|episode notes.*continue)` + wordEdgeAfter)
	japaneseMechanics = regexp.MustCompile(
		`(?:文字起こし|書き起こし|録音|音声)(?:が|は)(?:ない|無い|ありません|不足|利用でき|存在しない)` +
			`[^。！？\n]{0,45}(?:要約でき|まとめられ|内容を確認でき)|` +
			`^(?:文字起こし|書き起こし|録音|音声)(?:が|は)(?:ありません|利用できません|欠落しています)[。！]?$`)
	placeholder = regexp.MustCompile(`(?i)^(?:[\-—–….*` + pySpace + `]+|(?:new|unknown) moment.*|untitled|none|null|` +
		`in progress|processing[.…]*|transcribing[.…]*|writing notes[.…]*|conversation|talking|` +
		`discussion notes|discussion \p{Nd}+)$`)
	spaceRun = regexp.MustCompile(`[` + pySpace + `]+`)
)

func captureAvailability(value string) bool {
	for _, part := range sentences(value, true) {
		part = strings.TrimLeft(pyStrip(part), "-*• ")
		if mechanics.MatchString(part) || japaneseMechanics.MatchString(part) {
			return true
		}
	}
	return false
}

func safeText(value any) string {
	s, ok := value.(string)
	if !ok {
		return ""
	}
	text := pyStrip(s)
	if captureAvailability(text) || metaNarration.MatchString(text) {
		return ""
	}
	return text
}

func validTitle(value any) string {
	text := pyStrip(spaceRun.ReplaceAllString(safeText(value), " "))
	if text == "" || placeholder.MatchString(text) {
		return ""
	}
	return text
}

// safeBodyNonBlank is bool(safe_body(value).strip()).
func safeBodyNonBlank(value any) bool {
	s, ok := value.(string)
	if !ok {
		return false
	}
	if !captureAvailability(s) && !metaNarration.MatchString(s) {
		return pyStrip(s) != ""
	}
	for _, line := range splitlines(s) {
		for _, part := range sentences(line, false) {
			if safeText(part) == "" {
				continue
			}
			if p := pyStrip(part); p != "-" && p != "*" && p != "•" {
				return true
			}
		}
	}
	return false
}

// sentences is re.split(r'\n|(?<=[.!?])\s+(?=[A-Z])|(?<=[。！？])', s), without the "\n"
// alternative when newline is false. Empty parts may differ from Python's; every caller skips them.
func sentences(s string, newline bool) []string {
	var parts []string
	start := 0
	var prev rune
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		switch {
		case newline && r == '\n':
			parts = append(parts, s[start:i])
			start = i + size
		case (prev == '.' || prev == '!' || prev == '?') && isPySpace(r):
			j := i
			for j < len(s) {
				rj, sj := utf8.DecodeRuneInString(s[j:])
				if !isPySpace(rj) {
					break
				}
				j += sj
			}
			if j < len(s) && s[j] >= 'A' && s[j] <= 'Z' {
				parts = append(parts, s[start:i])
				start = j
				prev = ' '
				i = j
				continue
			}
		case prev == '。' || prev == '！' || prev == '？':
			parts = append(parts, s[start:i])
			start = i
		}
		prev = r
		i += size
	}
	return append(parts, s[start:])
}

// splitlines is Python's str.splitlines() without line ends.
func splitlines(s string) []string {
	var lines []string
	start := 0
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		switch r {
		case '\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', ' ', ' ':
			lines = append(lines, s[start:i])
			start = i + size
		case '\r':
			lines = append(lines, s[start:i])
			if i+1 < len(s) && s[i+1] == '\n' {
				size++
			}
			start = i + size
		}
		i += size
	}
	if start < len(s) {
		lines = append(lines, s[start:])
	}
	return lines
}

// --- Python value semantics ---

func isPySpace(r rune) bool {
	switch {
	case r >= '\t' && r <= '\r', r >= 0x1c && r <= 0x20, r == 0x85, r == 0xa0, r == 0x1680,
		r >= 0x2000 && r <= 0x200a, r == 0x2028, r == 0x2029, r == 0x202f, r == 0x205f, r == 0x3000:
		return true
	}
	return false
}

func pyStrip(s string) string { return strings.TrimFunc(s, isPySpace) }

// strNonBlank is bool(str(value or ”).strip()).
func strNonBlank(value any) bool {
	if s, ok := value.(string); ok {
		return pyStrip(s) != ""
	}
	return truthy(value)
}
