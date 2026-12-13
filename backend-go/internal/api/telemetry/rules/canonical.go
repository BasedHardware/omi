// Package rules holds every decision of the telemetry unit as pure functions of values:
// batch validation and planning, aggregate projection, fleet summary validation, feedback,
// CSAT, the unsubscribe token and announcement targeting. It reads no clock and does no I/O.
package rules

import (
	"encoding/json"
	"math"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

// CanonicalJSON renders a decoded JSON value exactly as Python's
// json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) does. Content
// hashes, series keys and shard ids are digests of this text and are shared with the Python
// backend, so the output is byte for byte Python's.
//
// Accepted value types are what a json.Decoder with UseNumber produces (nil, bool, string,
// json.Number, []any, map[string]any) plus the Go integers and map[string]string the rules
// build themselves.
func CanonicalJSON(value any) string {
	var b strings.Builder
	writeCanonical(&b, value)
	return b.String()
}

func writeCanonical(b *strings.Builder, value any) {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case string:
		writeCanonicalString(b, v)
	case json.Number:
		b.WriteString(pythonNumber(v))
	case int:
		b.WriteString(strconv.Itoa(v))
	case int64:
		b.WriteString(strconv.FormatInt(v, 10))
	case []any:
		writeCanonicalList(b, v)
	case map[string]any:
		writeCanonicalMap(b, v)
	case map[string]string:
		widened := make(map[string]any, len(v))
		for key, item := range v {
			widened[key] = item
		}
		writeCanonicalMap(b, widened)
	case map[string]int64:
		widened := make(map[string]any, len(v))
		for key, item := range v {
			widened[key] = item
		}
		writeCanonicalMap(b, widened)
	default:
		// A type the rules never build. Rendered as null so the function stays total.
		b.WriteString("null")
	}
}

func writeCanonicalList(b *strings.Builder, items []any) {
	b.WriteByte('[')
	for index, item := range items {
		if index > 0 {
			b.WriteByte(',')
		}
		writeCanonical(b, item)
	}
	b.WriteByte(']')
}

func writeCanonicalMap(b *strings.Builder, object map[string]any) {
	keys := make([]string, 0, len(object))
	for key := range object {
		keys = append(keys, key)
	}
	// Python sorts str keys by code point; for valid UTF-8 that is byte order.
	sort.Strings(keys)
	b.WriteByte('{')
	for index, key := range keys {
		if index > 0 {
			b.WriteByte(',')
		}
		writeCanonicalString(b, key)
		b.WriteByte(':')
		writeCanonical(b, object[key])
	}
	b.WriteByte('}')
}

const hexDigits = "0123456789abcdef"

func writeCanonicalString(b *strings.Builder, text string) {
	b.WriteByte('"')
	for _, r := range text {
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
		case r < 0x20 || (r >= 0x7f && r <= 0xffff):
			writeEscape(b, r)
		case r > 0xffff:
			high, low := surrogates(r)
			writeEscape(b, high)
			writeEscape(b, low)
		default:
			b.WriteRune(r)
		}
	}
	b.WriteByte('"')
}

// surrogates splits a code point above the basic plane into its UTF-16 pair, which is how
// Python writes it under ensure_ascii.
func surrogates(r rune) (rune, rune) {
	offset := r - 0x10000
	return 0xd800 + (offset >> 10), 0xdc00 + (offset & 0x3ff)
}

// writeEscape writes one UTF-16 code unit as \uXXXX. Callers pass a value below 0x10000.
func writeEscape(b *strings.Builder, unit rune) {
	b.WriteString(`\u`)
	b.WriteByte(hexDigits[(unit>>12)&0xf])
	b.WriteByte(hexDigits[(unit>>8)&0xf])
	b.WriteByte(hexDigits[(unit>>4)&0xf])
	b.WriteByte(hexDigits[unit&0xf])
}

// IsIntegerLiteral reports whether a JSON number is written as an integer. Python's json
// module makes an int from such a literal and a float from any literal with a fraction or
// an exponent, and the contract's integer fields accept only the former.
func IsIntegerLiteral(n json.Number) bool {
	text := n.String()
	return text != "" && !strings.ContainsAny(text, ".eE")
}

// pythonNumber renders a JSON number the way Python re-serialises it after json.loads.
func pythonNumber(n json.Number) string {
	text := n.String()
	if IsIntegerLiteral(n) {
		if strings.Trim(text, "-0") == "" {
			return "0"
		}
		return text
	}
	value, err := strconv.ParseFloat(text, 64)
	if err != nil && !math.IsInf(value, 0) {
		return "null"
	}
	return PythonFloatRepr(value)
}

// PythonFloatRepr is Python's repr(float): the shortest digits that round-trip, in fixed
// notation when the decimal exponent is in [-4, 16) and scientific notation otherwise.
func PythonFloatRepr(value float64) string {
	switch {
	case math.IsNaN(value):
		return "NaN"
	case math.IsInf(value, 1):
		return "Infinity"
	case math.IsInf(value, -1):
		return "-Infinity"
	}
	scientific := strconv.FormatFloat(value, 'e', -1, 64)
	mantissa, exponentText, _ := strings.Cut(scientific, "e")
	exponent, err := strconv.Atoi(exponentText)
	if err != nil {
		return scientific
	}
	if exponent >= -4 && exponent < 16 {
		fixed := strconv.FormatFloat(value, 'f', -1, 64)
		if !strings.Contains(fixed, ".") {
			fixed += ".0"
		}
		return fixed
	}
	sign := "+"
	if exponent < 0 {
		sign = "-"
		exponent = -exponent
	}
	digits := strconv.Itoa(exponent)
	if len(digits) < 2 {
		digits = "0" + digits
	}
	return mantissa + "e" + sign + digits
}

// PythonLen is len(str) in Python: the number of code points.
func PythonLen(text string) int {
	return utf8.RuneCountInString(text)
}

// PythonTruncate is text[:limit] in Python: the first limit code points.
func PythonTruncate(text string, limit int) string {
	if limit <= 0 {
		return ""
	}
	count := 0
	for index := range text {
		if count == limit {
			return text[:index]
		}
		count++
	}
	return text
}
