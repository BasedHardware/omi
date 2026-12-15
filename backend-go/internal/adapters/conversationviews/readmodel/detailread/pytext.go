package detailread

import (
	"bytes"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// cleanParentheticalRemovals propagates an emptied unit outward through nested parentheses:
// `\([^()\n]*\)` substituted until the text stops changing.
func cleanParentheticalRemovals(text string) string {
	for {
		var b strings.Builder
		for i := 0; i < len(text); {
			end := innerParenthetical(text, i)
			if end < 0 {
				b.WriteByte(text[i])
				i++
				continue
			}
			b.WriteString(cleanParenthetical(text[i:end]))
			i = end
		}
		if b.String() == text {
			return text
		}
		text = b.String()
	}
}

// innerParenthetical is the end of `\([^()\n]*\)` at i, or -1.
func innerParenthetical(text string, i int) int {
	if text[i] != '(' {
		return -1
	}
	k := i + 1
	for k < len(text) && text[k] != '(' && text[k] != ')' && text[k] != '\n' {
		k++
	}
	if k < len(text) && text[k] == ')' {
		return k + 1
	}
	return -1
}

func cleanParenthetical(value string) string {
	if !strings.Contains(value, removalMarker) && !strings.Contains(value, "\x01") {
		return value
	}
	if content := cleanSeparators(value[1 : len(value)-1]); content != "" {
		return "(" + content + ")"
	}
	return "\x01"
}

// cleanSeparators is _clean_separators.
func cleanSeparators(text string) string {
	text = strings.ReplaceAll(strings.ReplaceAll(text, removalMarker, ""), "\x01", "")
	text = strings.TrimFunc(text, func(r rune) bool { return pySpace(r) || r == ',' || r == ';' })
	var b strings.Builder
	for i := 0; i < len(text); {
		c := text[i]
		b.WriteByte(c)
		i++
		if c != ',' && c != ';' {
			continue
		}
		for j := i; ; {
			r, size := utf8.DecodeRuneInString(text[j:])
			for j < len(text) && pySpace(r) {
				j += size
				r, size = utf8.DecodeRuneInString(text[j:])
			}
			if j >= len(text) || text[j] != ',' && text[j] != ';' {
				break
			}
			j++
			i = j
		}
	}
	return b.String()
}

// cleanAfterRemoval is _clean_after_removal: five substitutions, each over the previous one's
// output, then the markers go and the text is stripped.
func cleanAfterRemoval(text string) string {
	text = collapseMarkers(text)
	text = markerBetweenBlanks(text)
	text = markerBeforePunctuation(text)
	text = markerBetweenWords(text)
	text = markerBeforeBlanks(text)
	return pyStrip(strings.ReplaceAll(text, removalMarker, ""))
}

// collapseMarkers is `\x00(?:[ \t]*\x00)+` → `\x00`.
func collapseMarkers(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		b.WriteByte(s[i])
		if s[i] != 0 {
			i++
			continue
		}
		next := i + 1
		for j := i + 1; ; {
			for j < len(s) && isBlank(s[j]) {
				j++
			}
			if j >= len(s) || s[j] != 0 {
				break
			}
			j++
			next = j
		}
		i = next
	}
	return b.String()
}

// blankRun returns the end of the run of spaces and tabs starting at i.
func blankRun(s string, i int) int {
	for i < len(s) && isBlank(s[i]) {
		i++
	}
	return i
}

// markerBetweenBlanks is `[ \t]+\x00[ \t]+` → ` `.
func markerBetweenBlanks(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		if !isBlank(s[i]) {
			b.WriteByte(s[i])
			i++
			continue
		}
		q := blankRun(s, i)
		if q+1 < len(s) && s[q] == 0 && isBlank(s[q+1]) {
			b.WriteByte(' ')
			i = blankRun(s, q+1)
			continue
		}
		b.WriteString(s[i:q])
		i = q
	}
	return b.String()
}

// markerBeforePunctuation is `[ \t]+\x00(?=[,.;:]|\n|$)` → “.
func markerBeforePunctuation(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		if !isBlank(s[i]) {
			b.WriteByte(s[i])
			i++
			continue
		}
		q := blankRun(s, i)
		if q < len(s) && s[q] == 0 && (q+1 == len(s) || strings.IndexByte(",.;:\n", s[q+1]) >= 0) {
			i = q + 1
			continue
		}
		b.WriteString(s[i:q])
		i = q
	}
	return b.String()
}

// markerBetweenWords is `(?<=\w)\x00[ \t]+(?=\w)` → ` `.
func markerBetweenWords(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		if s[i] == 0 && i > 0 {
			before, _ := utf8.DecodeLastRuneInString(s[:i])
			q := blankRun(s, i+1)
			after, _ := utf8.DecodeRuneInString(s[q:])
			if q > i+1 && q < len(s) && pyWord(before) && pyWord(after) {
				b.WriteByte(' ')
				i = q
				continue
			}
		}
		b.WriteByte(s[i])
		i++
	}
	return b.String()
}

// markerBeforeBlanks is `\x00[ \t]+` → “.
func markerBeforeBlanks(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		if s[i] == 0 {
			if q := blankRun(s, i+1); q > i+1 {
				i = q
				continue
			}
		}
		b.WriteByte(s[i])
		i++
	}
	return b.String()
}

// pySpace is str.isspace, which is also `\s` for a str pattern.
func pySpace(r rune) bool { return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f }

// pyWord is `\w` for a str pattern: str.isalnum() or underscore.
func pyWord(r rune) bool { return r == '_' || unicode.IsLetter(r) || unicode.IsNumber(r) }

// pyStrip is str.strip().
func pyStrip(s string) string { return strings.TrimFunc(s, pySpace) }

// pyDumps writes json.dumps(v, sort_keys=True, default=str) with Python's default separators
// and ensure_ascii. It reports false for a value docstore never produces.
func pyDumps(b *strings.Builder, v any) bool {
	switch x := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(x))
	case string:
		pyQuote(b, x)
	case int64:
		b.WriteString(strconv.FormatInt(x, 10))
	case int:
		b.WriteString(strconv.Itoa(x))
	case float64:
		b.WriteString(pyFloat(x))
	case time.Time:
		pyQuote(b, pyDatetime(x))
	case []byte:
		pyQuote(b, pyBytes(x))
	case []any:
		return pyDumpList(b, x)
	case map[string]any:
		return pyDumpDict(b, x)
	case readmodel.Row:
		return pyDumpDict(b, x)
	default:
		return false
	}
	return true
}

func pyDumpList(b *strings.Builder, list []any) bool {
	b.WriteByte('[')
	for i, item := range list {
		if i > 0 {
			b.WriteString(", ")
		}
		if !pyDumps(b, item) {
			return false
		}
	}
	b.WriteByte(']')
	return true
}

func pyDumpDict(b *strings.Builder, dict map[string]any) bool {
	keys := make([]string, 0, len(dict))
	for k := range dict {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	b.WriteByte('{')
	for i, k := range keys {
		if i > 0 {
			b.WriteString(", ")
		}
		pyQuote(b, k)
		b.WriteString(": ")
		if !pyDumps(b, dict[k]) {
			return false
		}
	}
	b.WriteByte('}')
	return true
}

// pyQuote is json's ensure_ascii string encoder.
func pyQuote(b *strings.Builder, s string) {
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"':
			b.WriteString(`\"`)
		case r == '\\':
			b.WriteString(`\\`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r >= ' ' && r <= '~':
			b.WriteRune(r)
		case r > 0xffff:
			r -= 0x10000
			fmt.Fprintf(b, `\u%04x\u%04x`, 0xd800+(r>>10), 0xdc00+(r&0x3ff))
		default:
			fmt.Fprintf(b, `\u%04x`, r)
		}
	}
	b.WriteByte('"')
}

// pyFloat is float.__repr__, which json uses for finite floats.
func pyFloat(f float64) string {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	case f == 0 && math.Signbit(f):
		return "-0.0"
	case f == 0:
		return "0.0"
	}
	sign := ""
	if f < 0 {
		sign, f = "-", -f
	}
	mantissa, exponent, _ := strings.Cut(strconv.FormatFloat(f, 'e', -1, 64), "e")
	exp := 0
	for _, c := range strings.TrimLeft(exponent, "+-") {
		exp = exp*10 + int(c-'0')
	}
	if strings.HasPrefix(exponent, "-") {
		exp = -exp
	}
	digits := strings.Replace(mantissa, ".", "", 1)
	if exp < -4 || exp >= 16 {
		return fmt.Sprintf("%s%se%+03d", sign, mantissa, exp)
	}
	if exp < 0 {
		return sign + "0." + strings.Repeat("0", -exp-1) + digits
	}
	if len(digits) <= exp+1 {
		return sign + digits + strings.Repeat("0", exp+1-len(digits)) + ".0"
	}
	return sign + digits[:exp+1] + "." + digits[exp+1:]
}

// pyDatetime is str(datetime) for an aware datetime: microseconds, shown only when non-zero.
func pyDatetime(t time.Time) string {
	s := t.Format("2006-01-02 15:04:05")
	if us := t.Nanosecond() / 1000; us != 0 {
		s += fmt.Sprintf(".%06d", us)
	}
	_, offset := t.Zone()
	sign := '+'
	if offset < 0 {
		sign, offset = '-', -offset
	}
	s += fmt.Sprintf("%c%02d:%02d", sign, offset/3600, offset%3600/60)
	if offset%60 != 0 {
		s += fmt.Sprintf(":%02d", offset%60)
	}
	return s
}

// pyBytes is str(bytes), the repr.
func pyBytes(raw []byte) string {
	quote := byte('\'')
	if bytes.IndexByte(raw, '\'') >= 0 && bytes.IndexByte(raw, '"') < 0 {
		quote = '"'
	}
	var b strings.Builder
	b.WriteByte('b')
	b.WriteByte(quote)
	for _, c := range raw {
		switch {
		case c == quote || c == '\\':
			b.WriteByte('\\')
			b.WriteByte(c)
		case c == '\t':
			b.WriteString(`\t`)
		case c == '\n':
			b.WriteString(`\n`)
		case c == '\r':
			b.WriteString(`\r`)
		case c < ' ' || c >= 0x7f:
			fmt.Fprintf(&b, `\x%02x`, c)
		default:
			b.WriteByte(c)
		}
	}
	b.WriteByte(quote)
	return b.String()
}
