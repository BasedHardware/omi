package rules

import (
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// CanonicalJSON encodes a document as Python's
// json.dumps(value, sort_keys=True, separators=(",", ":")) does, so a digest computed here
// equals one computed there. asciiOnly selects ensure_ascii. The value may hold strings,
// booleans, integers, nil, lists and string-keyed maps; anything else is not canonical.
func CanonicalJSON(value any, asciiOnly bool) (string, bool) {
	var b strings.Builder
	ok := writeCanonical(&b, value, asciiOnly)
	return b.String(), ok
}

func writeCanonical(b *strings.Builder, value any, asciiOnly bool) bool {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case string:
		writeString(b, v, asciiOnly)
	case []string:
		items := make([]any, len(v))
		for i, item := range v {
			items[i] = item
		}
		return writeList(b, items, asciiOnly)
	case []any:
		return writeList(b, v, asciiOnly)
	case map[string]any:
		return writeObject(b, v, asciiOnly)
	default:
		n, ok := asInt(value)
		if !ok {
			return false
		}
		b.WriteString(strconv.FormatInt(n, 10))
	}
	return true
}

func writeList(b *strings.Builder, items []any, asciiOnly bool) bool {
	b.WriteByte('[')
	for i, item := range items {
		if i > 0 {
			b.WriteByte(',')
		}
		if !writeCanonical(b, item, asciiOnly) {
			return false
		}
	}
	b.WriteByte(']')
	return true
}

func writeObject(b *strings.Builder, object map[string]any, asciiOnly bool) bool {
	keys := make([]string, 0, len(object))
	for key := range object {
		keys = append(keys, key)
	}
	// Python sorts keys by code point; for valid UTF-8 that is byte order.
	slices.Sort(keys)
	b.WriteByte('{')
	for i, key := range keys {
		if i > 0 {
			b.WriteByte(',')
		}
		writeString(b, key, asciiOnly)
		b.WriteByte(':')
		if !writeCanonical(b, object[key], asciiOnly) {
			return false
		}
	}
	b.WriteByte('}')
	return true
}

func writeString(b *strings.Builder, s string, asciiOnly bool) {
	const hex = "0123456789abcdef"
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
		case r < 0x20:
			b.WriteString(`\u00`)
			b.WriteByte(hex[r>>4])
			b.WriteByte(hex[r&0xf])
		case r < 0x7f || !asciiOnly:
			b.WriteRune(r)
		case r < 0x10000:
			writeEscape(b, r)
		default:
			r -= 0x10000
			writeEscape(b, 0xd800+(r>>10))
			writeEscape(b, 0xdc00+(r&0x3ff))
		}
	}
	b.WriteByte('"')
}

func writeEscape(b *strings.Builder, r rune) {
	const hex = "0123456789abcdef"
	b.WriteString(`\u`)
	for shift := 12; shift >= 0; shift -= 4 {
		b.WriteByte(hex[(r>>shift)&0xf])
	}
}

// asInt reads an integer from a decoded document: a Go integer, or a JSON number written
// without a fraction or exponent. A boolean or a floating-point value is not an integer.
func asInt(value any) (int64, bool) {
	switch v := value.(type) {
	case int:
		return int64(v), true
	case int64:
		return v, true
	case json.Number:
		n, err := strconv.ParseInt(v.String(), 10, 64)
		return n, err == nil
	}
	return 0, false
}

// textOf, boolOf and objectOf read a decoded value of the wanted type, or its zero value.
func textOf(value any) string {
	if s, ok := value.(string); ok {
		return s
	}
	return ""
}

func boolOf(value any) bool {
	b, ok := value.(bool)
	return ok && b
}

func objectOf(value any) map[string]any {
	if object, ok := value.(map[string]any); ok {
		return object
	}
	return nil
}

func asString(value any) (string, bool) {
	s, ok := value.(string)
	return s, ok && utf8.ValidString(s)
}

// deepCopy copies a decoded document, turning every integer into int64 so that two copies
// of the same document compare and encode identically whatever decoded them.
func deepCopy(value any) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = deepCopy(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = deepCopy(item)
		}
		return out
	case []string:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = item
		}
		return out
	}
	if n, ok := asInt(value); ok {
		return n
	}
	return value
}
