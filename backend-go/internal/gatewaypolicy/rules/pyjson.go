package rules

import (
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Three decisions depend on the exact bytes Python's json.dumps writes: the canary bucket
// and the two cache keys are hashes of them, and the cacheable-prefix estimate is their
// length. EncodeJSON reproduces those bytes for the dynamic value types.

// JSONStyle selects one of the forms json.dumps is called with.
type JSONStyle struct {
	// Compact is separators=(',', ':'); otherwise the default ', ' and ': '.
	Compact bool
	// ASCII is ensure_ascii=True: every character outside printable ASCII is escaped.
	ASCII bool
}

// Digest returns the lower-case hexadecimal SHA-256 of material. The rules take it as an
// argument because this package does no hashing of its own.
type Digest func(material string) string

// EncodeJSON writes value as Python's json.dumps would, with object keys sorted.
func EncodeJSON(value any, style JSONStyle) string {
	var b strings.Builder
	writeJSON(&b, value, style)
	return b.String()
}

func writeJSON(b *strings.Builder, value any, style JSONStyle) {
	switch typed := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(typed))
	case string:
		writeJSONString(b, typed, style.ASCII)
	case json.Number:
		b.WriteString(pyNumber(typed))
	case []any:
		writeJSONList(b, typed, style)
	case map[string]any:
		writeJSONObject(b, typed, style)
	default:
		// Not one of the dynamic value types: fall back to Go's own encoding.
		raw, err := json.Marshal(typed)
		if err != nil {
			raw = []byte("null")
		}
		b.Write(raw)
	}
}

func itemSeparator(style JSONStyle) string {
	if style.Compact {
		return ","
	}
	return ", "
}

func writeJSONList(b *strings.Builder, items []any, style JSONStyle) {
	b.WriteByte('[')
	for index, item := range items {
		if index > 0 {
			b.WriteString(itemSeparator(style))
		}
		writeJSON(b, item, style)
	}
	b.WriteByte(']')
}

func writeJSONObject(b *strings.Builder, object map[string]any, style JSONStyle) {
	keys := make([]string, 0, len(object))
	for key := range object {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	b.WriteByte('{')
	for index, key := range keys {
		if index > 0 {
			b.WriteString(itemSeparator(style))
		}
		writeJSONString(b, key, style.ASCII)
		b.WriteByte(':')
		if !style.Compact {
			b.WriteByte(' ')
		}
		writeJSON(b, object[key], style)
	}
	b.WriteByte('}')
}

func shortEscape(r rune) string {
	switch r {
	case '"':
		return `\"`
	case '\\':
		return `\\`
	case '\n':
		return `\n`
	case '\r':
		return `\r`
	case '\t':
		return `\t`
	case '\b':
		return `\b`
	case '\f':
		return `\f`
	}
	return ""
}

const (
	hexDigits     = "0123456789abcdef"
	firstPrinting = 0x20
	lastPrinting  = 0x7e
	bmpLimit      = 0x10000
	highSurrogate = 0xd800
	lowSurrogate  = 0xdc00
	surrogateBits = 10
	surrogateMask = 0x3ff
)

func writeUnicodeEscape(b *strings.Builder, unit rune) {
	b.WriteString(`\u`)
	for shift := 12; shift >= 0; shift -= 4 {
		b.WriteByte(hexDigits[(unit>>shift)&0xf])
	}
}

func writeJSONString(b *strings.Builder, s string, ascii bool) {
	b.WriteByte('"')
	for _, r := range s {
		short := shortEscape(r)
		switch {
		case short != "":
			b.WriteString(short)
		case r < firstPrinting, ascii && r > lastPrinting && r < bmpLimit:
			writeUnicodeEscape(b, r)
		case ascii && r >= bmpLimit:
			r -= bmpLimit
			writeUnicodeEscape(b, highSurrogate+(r>>surrogateBits))
			writeUnicodeEscape(b, lowSurrogate+(r&surrogateMask))
		default:
			b.WriteRune(r)
		}
	}
	b.WriteByte('"')
}

// pyNumber is how Python writes back a number it parsed: an integer literal unchanged, any
// other literal as the repr of its float.
func pyNumber(n json.Number) string {
	literal := string(n)
	if isIntLiteral(n) {
		if strings.Trim(literal, "-0") == "" {
			return "0"
		}
		return literal
	}
	f, err := strconv.ParseFloat(literal, 64)
	if err != nil && !math.IsInf(f, 0) {
		return literal
	}
	return pyFloat(f)
}

const (
	reprMinExponent = -4
	reprMaxExponent = 16
)

// pyFloat is repr(float): the shortest digits that round-trip, in fixed notation with at
// least one decimal unless the exponent is below -4 or at least 16.
func pyFloat(f float64) string {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	}
	scientific := strconv.FormatFloat(f, 'e', -1, 64)
	exponent, err := strconv.Atoi(scientific[strings.IndexByte(scientific, 'e')+1:])
	if err == nil && (exponent < reprMinExponent || exponent >= reprMaxExponent) {
		return scientific
	}
	fixed := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(fixed, ".") {
		fixed += ".0"
	}
	return fixed
}

// codePoints is Python's len() of a string.
func codePoints(s string) int64 {
	return int64(utf8.RuneCountInString(s))
}
