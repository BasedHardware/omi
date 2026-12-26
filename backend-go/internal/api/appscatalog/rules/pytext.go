package rules

import (
	"math"
	"strconv"
	"strings"
	"unicode"
)

// Title is Python's str.title: the first letter of each run of letters is title-cased and
// the rest lower-cased. The catalog uses it to name a capability or category it has no
// title for.
func Title(s string) string {
	var out strings.Builder
	inWord := false
	for _, r := range s {
		cased := unicode.IsUpper(r) || unicode.IsLower(r) || unicode.IsTitle(r)
		switch {
		case cased && inWord:
			out.WriteRune(unicode.ToLower(r))
		case cased:
			out.WriteRune(unicode.ToTitle(r))
		default:
			out.WriteRune(r)
		}
		inWord = cased
	}
	return out.String()
}

// CapabilityTitle names a capability the catalog has no title for.
func CapabilityTitle(id string) string { return strings.ReplaceAll(Title(id), "_", " ") }

// CategoryTitle names a category the catalog has no title for.
func CategoryTitle(id string) string { return strings.ReplaceAll(Title(id), "-", " ") }

// FloatJSON writes a float the way Python's json module does (float.__repr__): the shortest
// digits that round-trip, always with a fraction or an exponent, so 4 is "4.0". Clients
// decode these fields as doubles and reject an integer literal. A value JSON cannot carry
// (NaN, an infinity) is "null".
func FloatJSON(f float64) string {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return "null"
	}
	mantissa, exponent, _ := strings.Cut(strconv.FormatFloat(f, 'e', -1, 64), "e")
	exp, err := strconv.Atoi(exponent)
	if err != nil {
		return "null"
	}
	sign := ""
	if strings.HasPrefix(mantissa, "-") {
		sign, mantissa = "-", mantissa[1:]
	}
	digits := strings.Replace(mantissa, ".", "", 1)
	point := exp + 1 // position of the decimal point within digits
	if point <= -4 || point > 16 {
		return sign + scientific(digits, exp)
	}
	return sign + fixed(digits, point)
}

func fixed(digits string, point int) string {
	switch {
	case point <= 0:
		return "0." + strings.Repeat("0", -point) + digits
	case point >= len(digits):
		return digits + strings.Repeat("0", point-len(digits)) + ".0"
	default:
		return digits[:point] + "." + digits[point:]
	}
}

func scientific(digits string, exp int) string {
	out := digits[:1]
	if len(digits) > 1 {
		out += "." + digits[1:]
	}
	sign := "+"
	if exp < 0 {
		sign, exp = "-", -exp
	}
	text := strconv.Itoa(exp)
	if len(text) < 2 {
		text = "0" + text
	}
	return out + "e" + sign + text
}
