package memorystore

import (
	"bytes"
	"encoding/json"
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

func labelsAllow(f fields, own bool) bool {
	if !restrictedLabels(f) {
		return true
	}
	labels, ok := f["sensitivity_labels"].([]any)
	if !own || !ok {
		return false
	}
	allowGuess := f.flag("user_asserted")
	for _, v := range labels {
		label, ok := v.(string)
		if !ok {
			return false
		}
		switch strings.ToLower(strings.TrimSpace(label)) {
		case "credential", "identity_authentication":
			return false
		case "secret", "intimate", "minor", "minors", "workplace_confidential":
			allowGuess = false
		}
	}
	texts := []string{f.text("content"), f.text("body"), normalizedSlot(f)}
	if trigger := f.object("trigger_condition"); len(trigger) > 0 {
		var b bytes.Buffer
		encoder := json.NewEncoder(&b)
		encoder.SetEscapeHTML(false)
		if err := encoder.Encode(trigger); err != nil {
			return false
		}
		texts = append(texts, spacedTrigger(b.Bytes()))
	}
	if tags, ok := f.object("promotion")["tags"].([]any); ok {
		for _, tag := range tags {
			texts = append(texts, fmt.Sprint(tag))
		}
	}
	return !slices.ContainsFunc(texts, func(s string) bool { return ownerTextHidden(s, allowGuess) })
}

// Match json.dumps separators without changing punctuation in quoted strings.
func spacedTrigger(encoded []byte) string {
	var out strings.Builder
	quoted := false
	for i := 0; i < len(encoded); i++ {
		c := encoded[i]
		out.WriteByte(c)
		switch c {
		case '\\':
			i++
			out.WriteByte(encoded[i])
		case '"':
			quoted = !quoted
		case ',', ':':
			if !quoted {
				out.WriteByte(' ')
			}
		}
	}
	return strings.TrimSuffix(out.String(), "\n")
}

func pythonSpace(r rune) bool {
	return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f
}

func normalizeOwnerText(s string) string {
	folded := cases.Fold().String(norm.NFKC.String(s))
	cleaned := strings.Map(func(r rune) rune {
		switch {
		case r >= 0x300 && r <= 0x36f || r >= 0x64b && r <= 0x652 || unicode.Is(unicode.Cf, r):
			return -1
		case r == '٬':
			return ','
		case r == '٫':
			return '.'
		case r == '–' || r == '—' || r == '−':
			return '-'
		case r > 127 && unicode.IsDigit(r):
			start := r
			for unicode.IsDigit(start - 1) {
				start--
			}
			return '0' + (r-start)%10
		case r != ' ' && pythonSpace(r):
			// Python distinguishes literal spaces in numbers from regex whitespace.
			return '\t'
		}
		return r
	}, norm.NFD.String(folded))
	return norm.NFC.String(cleaned)
}

var (
	groupedAmount = regexp.MustCompile(`\d{1,3}(?:,\d{2,3})*,\d{3}(?:\.\d{1,2})?|\d{1,3}\.\d{3}(?:,\d{1,2})?`)
	moneyAmount   = regexp.MustCompile(`(?:` + currencySign + `\s?|` + startWord + currencyWord + `\s)\d(?:[\d.,' ]{0,20}\d)?` +
		`|\d(?:[\d.,' ]{0,20}\s?` + currencySign + `|[\d.,' ]{0,20}[.,'\s]` + currencyWord + endWord + `)`)
	measure     = regexp.MustCompile(`\d{1,5}(?:[.,]\d+)?\s?(?:%|(?:mg|mcg|ug|g|kg|lbs?|ml|l|cm|mm|m|km|kcal|cal|bpm|iu|steps?|hours?|days?|мг|кг|мл|км|шагов)` + endWord + `|毫克|公斤|歩|步|ミリ|グラム|キロ|밀리그램|킬로|보` + endWord + `|मिलीग्राम|مجم|ملغ)`)
	clockTime   = regexp.MustCompile(`(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?`)
	digitRun    = regexp.MustCompile(`\d+`)
	threeDigits = regexp.MustCompile(`\d{3}`)
	namedDigits = regexp.MustCompile(`\d[ .\-/]?\d[ .\-/]?\d`)
	countUnit   = regexp.MustCompile(`^\d{1,4}[a-zа-я]+$`)
	spokenSpace = regexp.MustCompile(`[\s,\-]+`)
)

// RE2 has no lookaround. Check the neighbors before removing ordinary
// quantities so a substring of a longer number cannot mask the full value.
func stripQuantity(text string, re *regexp.Regexp, left, right string) string {
	var b strings.Builder
	last := 0
	for _, m := range re.FindAllStringIndex(text, -1) {
		a, z := m[0], m[1]
		if a > 0 && strings.IndexByte(left, text[a-1]) >= 0 || z < len(text) && strings.IndexByte(right, text[z]) >= 0 {
			continue
		}
		if re == groupedAmount && z+1 < len(text) && strings.ContainsAny(text[z:z+1], ".,") && text[z+1] >= '0' && text[z+1] <= '9' {
			continue
		}
		b.WriteString(text[last:a])
		b.WriteString(" | ")
		last = z
	}
	b.WriteString(text[last:])
	return b.String()
}

func ownerTextHidden(text string, allowGuess bool) bool {
	if text == "" {
		return false
	}
	if secretPattern.MatchString(text) {
		return true
	}
	normalized := normalizeOwnerText(text)
	if secretWords.MatchString(normalized) {
		return true
	}
	const digits = "0123456789"
	rest := stripQuantity(normalized, groupedAmount, digits+".,-/", digits+"-/")
	rest = stripQuantity(rest, moneyAmount, digits+"-/", "")
	rest = stripQuantity(rest, measure, digits+"-/.", "")
	rest = stripQuantity(rest, clockTime, digits, digits)
	if slices.ContainsFunc(textNumber.FindAllString(rest, -1), longNumber) || threeDigits.MatchString(rest) && letterCount(normalized) < 3 {
		return true
	}
	context := contextWords.MatchString(normalized)
	if context && namedDigits.MatchString(rest) {
		return true
	}
	if allowGuess && !context {
		return false
	}
	return spokenNumber(normalized) || slices.ContainsFunc(mixedToken.FindAllString(rest, -1), isMixedToken) ||
		slices.ContainsFunc(strings.Fields(rest), func(v string) bool { return utf8.RuneCountInString(v) >= 8 && symbolToken.MatchString(v) })
}

func spokenNumber(text string) bool {
	for _, m := range chineseNumber.FindAllStringIndex(text, -1) {
		if !strings.HasPrefix(text[m[1]:], "年") {
			return true
		}
	}
	for _, v := range enSpoken.FindAllString(text, -1) {
		phrase := strings.TrimFunc(v, func(r rune) bool { return !unicode.IsLetter(r) })
		if !spokenYear.MatchString(spokenSpace.ReplaceAllString(phrase, " ")) {
			return true
		}
	}
	if frSpoken.MatchString(frenchCompound.ReplaceAllString(text, "vingt")) {
		return true
	}
	for _, re := range []*regexp.Regexp{esSpoken, ptSpoken, deSpoken, itSpoken, ruSpoken, hiSpoken, arSpoken, jaSpoken, koSpoken} {
		if re.MatchString(text) {
			return true
		}
	}
	return false
}

func letterCount(text string) int {
	n := 0
	for _, r := range text {
		if unicode.IsLetter(r) {
			n++
		}
	}
	return n
}

func isMixedToken(token string) bool {
	if token == "covid19" || letterCount(token) == 0 || !digitRun.MatchString(token) {
		return false
	}
	if !strings.ContainsAny(token, "-_") {
		return utf8.RuneCountInString(token) >= 6 && !countUnit.MatchString(token)
	}
	n := 0
	for _, v := range digitRun.FindAllString(token, -1) {
		if !calendarYear(v) {
			n += len(v)
		}
	}
	return n >= 4 || slices.ContainsFunc(strings.FieldsFunc(token, func(r rune) bool { return r == '-' || r == '_' }), isMixedToken)
}

func calendarYear(v string) bool { return len(v) == 4 && (v[:2] == "19" || v[:2] == "20") }

func calendarDate(v []string) bool {
	if len(v) != 3 || slices.ContainsFunc(v, func(s string) bool { return len(s) > 4 }) {
		return false
	}
	a, errA := strconv.Atoi(v[0])
	b, errB := strconv.Atoi(v[1])
	c, errC := strconv.Atoi(v[2])
	if errA != nil || errB != nil || errC != nil {
		return false
	}
	valid := func(y, m, d int) bool {
		t := time.Date(y, time.Month(m), d, 0, 0, 0, 0, time.UTC)
		return int(t.Month()) == m && t.Day() == d
	}
	if len(v[0]) == 4 {
		return calendarYear(v[0]) && valid(a, b, c)
	}
	if len(v[2]) == 4 {
		if !calendarYear(v[2]) {
			return false
		}
	} else {
		c = 2000 + c%100
	}
	return valid(c, a, b) || valid(c, b, a)
}

func longNumber(text string) bool {
	chunks := digitRun.FindAllString(text, -1)
	if calendarDate(chunks) || len(chunks) == 2 && calendarYear(chunks[0]) && calendarYear(chunks[1]) {
		return false
	}
	total, longest := 0, 0
	for _, v := range chunks {
		total += len(v)
		longest = max(longest, len(v))
	}
	return total >= 7 || longest >= 6 || len(chunks) >= 4 && longest == 1 || len(chunks) == 3 && total == 6 && longest == 2 || len(chunks[0]) >= 4 && chunks[0][0] == '0'
}
