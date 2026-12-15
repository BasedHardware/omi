package homeproject

// Python semantics the projection relies on: text safety, splitting, parsing, truthiness.

import (
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// Python's \s for str patterns: str.isspace characters.
const pySpaceClass = `\t\n\v\f\r \x{1c}-\x{1f}\x{85}\p{Z}`

var (
	// summary_quality._MECHANICS.
	mechanicsRe = regexp.MustCompile(`(?i)\b(?:missing from (?:the )?transcript(?:[.!?]|$)|` +
		`(?:not|never) (?:in|captured in|present in) (?:the )?transcript(?:[.!?]|$)|` +
		`^(?:(?:the |this |our )?transcript (?:is |was |remains )?` +
		`(?:missing|unavailable|incomplete|empty)|missing transcript)[.!]?$|` +
		`^(?:this |the |our )?(?:audio|capture|recording|transcription) ` +
		`(?:is |was |remains )?(?:missing|unavailable|pending|incomplete)[.!]?$|` +
		`(?:audio gaps?|pipeline failures?) (?:prevent|preclude) (?:a |the )?(?:recap|summary|notes)\b|` +
		`^(?:still|awaiting|pending|finishing) (?:processing|transcription) (?:the |this |our )?` +
		`(?:recording|capture|audio|transcript)[.!]?$|` +
		`(?:no|insufficient|without) (?:usable )?(?:transcript|audio|recording) (?:evidence |content )?` +
		`(?:is available|to (?:summarize|recap)|for (?:a |the )?(?:summary|recap)))`)
	// summary_quality._META_NARRATION.
	metaNarrationRe = regexp.MustCompile(
		`(?i)\b(?:(?:a |the )?(?:speaker discusses|conversation covers)|episode notes.*continue)\b`)
	// summary_quality._JAPANESE_MECHANICS.
	japaneseMechanicsRe = regexp.MustCompile(`(?:文字起こし|書き起こし|録音|音声)(?:が|は)` +
		`(?:ない|無い|ありません|不足|利用でき|存在しない)[^。！？\n]{0,45}(?:要約でき|まとめられ|内容を確認でき)|` +
		`^(?:文字起こし|書き起こし|録音|音声)(?:が|は)(?:ありません|利用できません|欠落しています)[。！]?$`)
	// summary_quality._PLACEHOLDER, as fullmatch.
	placeholderRe = regexp.MustCompile(`(?i)^(?:^(?:[-—–….*` + pySpaceClass + `]+|(?:new|unknown) moment.*|` +
		`untitled|none|null|in progress|processing[.…]*|transcribing[.…]*|writing notes[.…]*|conversation|` +
		`talking|discussion notes|discussion \p{Nd}+)$)$`)
	// home_titles._FALLBACK_TITLE, as fullmatch.
	fallbackTitleRe = regexp.MustCompile(`(?i)^discussion (?:notes|\p{Nd}+)$`)
	pySpaceRunRe    = regexp.MustCompile(`[` + pySpaceClass + `]+`)
)

// validTitle is summary_quality.valid_title.
func validTitle(v any) string {
	text := pyStrip(pySpaceRunRe.ReplaceAllString(safeText(v), " "))
	if text == "" || placeholderRe.MatchString(text) {
		return ""
	}
	return text
}

// safeText is summary_quality.safe_text.
func safeText(v any) string {
	text := ""
	if s, ok := v.(string); ok {
		text = pyStrip(s)
	}
	if captureAvailability(text) || wordMatch(metaNarrationRe, text) {
		return ""
	}
	return text
}

// safeBody is summary_quality.safe_body.
func safeBody(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	if !captureAvailability(s) && !wordMatch(metaNarrationRe, s) {
		return s
	}
	var kept []string
	for _, line := range pySplitlines(s) {
		for _, part := range splitSentences(line, false) {
			switch pyStrip(part) {
			case "-", "*", "•":
				continue
			}
			if safeText(part) != "" {
				kept = append(kept, part)
			}
		}
	}
	return strings.Join(kept, "\n")
}

// captureAvailability is summary_quality.capture_availability.
func captureAvailability(s string) bool {
	for _, part := range splitSentences(s, true) {
		trimmed := strings.TrimLeft(pyStrip(part), "-*• ")
		if wordMatch(mechanicsRe, trimmed) || japaneseMechanicsRe.MatchString(trimmed) {
			return true
		}
	}
	return false
}

// wordMatch runs a pattern that uses \b with Python's Unicode word boundary. Go's \b knows
// only ASCII word characters, so every other letter or number becomes '_' first: a word
// character to Go's \b, absent from these patterns, and matched by '.' as the original was.
// A rune whose case folding reaches an ASCII letter (K, ſ) stays, so (?i) still matches it.
func wordMatch(re *regexp.Regexp, s string) bool {
	return re.MatchString(strings.Map(func(r rune) rune {
		if r < utf8.RuneSelf || (!unicode.IsLetter(r) && !unicode.IsNumber(r)) || foldsToASCII(r) {
			return r
		}
		return '_'
	}, s))
}

func foldsToASCII(r rune) bool {
	for f := unicode.SimpleFold(r); f != r; f = unicode.SimpleFold(f) {
		if f < utf8.RuneSelf {
			return true
		}
	}
	return false
}

// isFallbackTitle is home_titles.is_fallback_title.
func isFallbackTitle(v any) bool {
	s, ok := v.(string)
	return ok && fallbackTitleRe.MatchString(pyStrip(pySpaceRunRe.ReplaceAllString(s, " ")))
}

// splitSentences is re.split(r'\n|(?<=[.!?])\s+(?=[A-Z])|(?<=[。！？])', s) (newline true) or
// the same pattern without its first alternative, with Python 3.7+ empty-match rules.
func splitSentences(s string, newline bool) []string {
	rs := []rune(s)
	var parts []string
	last, pos, mustAdvance := 0, 0, false
	for {
		start, end, ok := nextSentenceSplit(rs, pos, mustAdvance, newline)
		if !ok {
			break
		}
		parts = append(parts, string(rs[last:start]))
		mustAdvance = start == end
		last, pos = end, end
	}
	return append(parts, string(rs[last:]))
}

func nextSentenceSplit(rs []rune, from int, mustAdvance, newline bool) (start, end int, ok bool) {
	for i := from; i <= len(rs); i++ {
		if newline && i < len(rs) && rs[i] == '\n' {
			return i, i + 1, true
		}
		if i > 0 && i < len(rs) && strings.ContainsRune(".!?", rs[i-1]) && isPySpace(rs[i]) {
			j := i
			for j < len(rs) && isPySpace(rs[j]) {
				j++
			}
			if j < len(rs) && rs[j] >= 'A' && rs[j] <= 'Z' {
				return i, j, true
			}
		}
		if i > 0 && strings.ContainsRune("。！？", rs[i-1]) && (!mustAdvance || i != from) {
			return i, i, true
		}
	}
	return 0, 0, false
}

// pySplitlines is str.splitlines().
func pySplitlines(s string) []string {
	var lines []string
	rs := []rune(s)
	last := 0
	for i := 0; i < len(rs); i++ {
		switch rs[i] {
		case '\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', ' ', ' ':
		case '\r':
			lines = append(lines, string(rs[last:i]))
			if i+1 < len(rs) && rs[i+1] == '\n' {
				i++
			}
			last = i + 1
			continue
		default:
			continue
		}
		lines = append(lines, string(rs[last:i]))
		last = i + 1
	}
	if last < len(rs) {
		lines = append(lines, string(rs[last:]))
	}
	return lines
}

func isPySpace(r rune) bool {
	switch {
	case r >= '\t' && r <= '\r', r == ' ', r >= 0x1c && r <= 0x1f, r == 0x85:
		return true
	}
	return unicode.Is(unicode.Z, r)
}

func pyStrip(s string) string { return strings.TrimFunc(s, isPySpace) }

// pyInt is int(s) for a decimal string: whitespace, a sign, Unicode digits and single underscores between digits.
func pyInt(s string) (int64, bool) {
	t := asciiDigits(pyStrip(s))
	if t != "" && (t[0] == '+' || t[0] == '-') {
		if !pyDigits(t[1:]) {
			return 0, false
		}
	} else if !pyDigits(t) {
		return 0, false
	}
	n, err := strconv.ParseInt(strings.ReplaceAll(t, "_", ""), 10, 64)
	return n, err == nil
}

func pyDigits(t string) bool {
	if t == "" || t[0] == '_' || t[len(t)-1] == '_' || strings.Contains(t, "__") {
		return false
	}
	for _, r := range t {
		if (r < '0' || r > '9') && r != '_' {
			return false
		}
	}
	return true
}

// asciiDigits rewrites Unicode decimal digits (category Nd) as ASCII, as int() and float() read
// them. Nd digits come in runs that start at zero, so a digit's value is its offset mod 10.
func asciiDigits(s string) string {
	return strings.Map(func(r rune) rune {
		if r < utf8.RuneSelf || !unicode.IsDigit(r) {
			return r
		}
		start := r
		for unicode.IsDigit(start - 1) {
			start--
		}
		return '0' + (r-start)%10
	}, s)
}

var pyFloatRe = regexp.MustCompile(`^[+-]?(?:(?:\d(?:_?\d)*)?\.?\d(?:_?\d)*|\d(?:_?\d)*\.)(?:[eE][+-]?\d(?:_?\d)*)?$`)

// pyFloat is float(s): decimal literals with underscores, inf, infinity and nan.
func pyFloat(s string) (float64, bool) {
	t := asciiDigits(pyStrip(s))
	body := t
	if body != "" && (body[0] == '+' || body[0] == '-') {
		body = body[1:]
	}
	switch strings.ToLower(body) {
	case "nan":
		return math.NaN(), true
	case "inf", "infinity":
		f, err := strconv.ParseFloat(t, 64)
		return f, err == nil
	}
	if !pyFloatRe.MatchString(t) {
		return 0, false
	}
	f, err := strconv.ParseFloat(strings.ReplaceAll(t, "_", ""), 64)
	return f, err == nil || math.IsInf(f, 0)
}

// parseISO is datetime.fromisoformat(s.replace('Z', '+00:00')) for RFC 3339 shapes; naive is UTC.
func parseISO(s string) (time.Time, bool) {
	s = strings.ReplaceAll(s, "Z", "+00:00")
	for _, layout := range []string{
		"2006-01-02T15:04:05.999999999-07:00", "2006-01-02T15:04:05.999999999",
		"2006-01-02 15:04:05.999999999-07:00", "2006-01-02 15:04:05.999999999",
		"2006-01-02T15:04-07:00", "2006-01-02T15:04", "2006-01-02",
	} {
		if t, err := time.Parse(layout, s); err == nil {
			return micro(t), true
		}
	}
	return time.Time{}, false
}

// clockValue is transcribing_hold._utc over a datetime or an ISO string.
func clockValue(v any) (time.Time, bool) {
	if s, ok := v.(string); ok {
		return parseISO(s)
	}
	return asTime(v)
}

func asTime(v any) (time.Time, bool) {
	t, ok := v.(time.Time)
	return micro(t), ok
}

func micro(t time.Time) time.Time { return t.Truncate(time.Microsecond) }

func microsOf(t time.Time) int64 { return t.Unix()*1_000_000 + int64(t.Nanosecond()/1000) }

// timestamp is datetime.timestamp() for an aware datetime.
func timestamp(t time.Time) float64 { return float64(microsOf(micro(t))) / 1e6 }

func finite(f float64) bool { return !math.IsInf(f, 0) && !math.IsNaN(f) }

// number is isinstance(v, (int, float)) and not isinstance(v, bool).
func number(v any) (float64, bool) {
	switch n := v.(type) {
	case int64:
		return float64(n), true
	case int:
		return float64(n), true
	case float64:
		return n, true
	}
	return 0, false
}

func isTrue(v any) bool {
	b, ok := v.(bool)
	return ok && b
}

func isFalse(v any) bool {
	b, ok := v.(bool)
	return ok && !b
}

func asList(v any) []any {
	if l, ok := v.([]any); ok {
		return l
	}
	return nil
}

func asMap(v any) (map[string]any, bool) {
	switch m := v.(type) {
	case map[string]any:
		return m, true
	case readmodel.Row:
		return m, true
	case readmodel.Served:
		return m, true
	}
	return nil, false
}

// structuredOf is row.get('structured') or {}.
func structuredOf(row map[string]any) map[string]any {
	if m, ok := asMap(row[keyStructured]); ok {
		return m
	}
	return map[string]any{}
}

// setTitle is {**(row.get('structured') or {}), 'title': title} on the row's own copy.
func setTitle(row map[string]any, title any) {
	m, ok := asMap(row[keyStructured])
	if !ok {
		m = map[string]any{}
		row[keyStructured] = m
	}
	m[keyTitle] = title
}

// truthy is Python's bool(v) for the values a decoded row holds.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case int:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case []byte:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	case readmodel.Row:
		return len(x) > 0
	}
	return true
}

// strNonBlank is bool(str(v or "").strip()).
func strNonBlank(v any) bool {
	if !truthy(v) {
		return false
	}
	if s, ok := v.(string); ok {
		return pyStrip(s) != ""
	}
	return true
}

// pyEq is Python's == over decoded values: numbers compare across int, float and bool.
func pyEq(a, b any) bool {
	if x, ok := pyNumber(a); ok {
		y, ok := pyNumber(b)
		return ok && x == y
	}
	switch x := a.(type) {
	case nil:
		return b == nil
	case string:
		y, ok := b.(string)
		return ok && x == y
	case time.Time:
		y, ok := b.(time.Time)
		return ok && micro(x).Equal(micro(y))
	case []any:
		y, ok := b.([]any)
		return ok && listsEqual(x, y)
	case map[string]any:
		y, ok := asMap(b)
		return ok && mapsEqual(x, y)
	}
	return false
}

func listsEqual(x, y []any) bool {
	if len(x) != len(y) {
		return false
	}
	for i := range x {
		if !pyEq(x[i], y[i]) {
			return false
		}
	}
	return true
}

func mapsEqual(x, y map[string]any) bool {
	if len(x) != len(y) {
		return false
	}
	for k, v := range x {
		w, ok := y[k]
		if !ok || !pyEq(v, w) {
			return false
		}
	}
	return true
}

func pyNumber(v any) (float64, bool) {
	if b, ok := v.(bool); ok {
		if b {
			return 1, true
		}
		return 0, true
	}
	return number(v)
}

func cloneMap(m map[string]any) map[string]any {
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = cloneValue(v)
	}
	return out
}

func cloneValue(v any) any {
	switch x := v.(type) {
	case map[string]any:
		return cloneMap(x)
	case readmodel.Row:
		return cloneMap(x)
	case readmodel.Served:
		return cloneMap(x)
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = cloneValue(e)
		}
		return out
	}
	return v
}
