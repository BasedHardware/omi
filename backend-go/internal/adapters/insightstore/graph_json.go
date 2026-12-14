package insightstore

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
	"unicode/utf16"
)

func contractID(namespace string, value map[string]any) string {
	raw, err := canonicalJSON(value)
	if err != nil {
		return ""
	}
	sum := sha256.Sum256(append([]byte(namespace+"|"), raw...))
	return hex.EncodeToString(sum[:])
}

func canonicalJSON(value any) ([]byte, error) {
	var b strings.Builder
	if !appendValue(&b, value, 0) {
		return nil, errors.New("invalid canonical JSON value")
	}
	return []byte(b.String()), nil
}

func appendValue(b *strings.Builder, value any, depth int) bool {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case int64:
		b.WriteString(strconv.FormatInt(v, 10))
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return false
		}
		b.WriteString(pythonFloat(v))
	case string:
		appendQuoted(b, v)
	case map[string]any:
		return appendObject(b, v, depth)
	case []any:
		return appendList(b, v, depth)
	default:
		return false
	}
	return true
}

func appendObject(b *strings.Builder, obj map[string]any, depth int) bool {
	if depth > 10 {
		return false
	}
	b.WriteByte('{')
	for i, key := range slices.Sorted(maps.Keys(obj)) {
		if i != 0 {
			b.WriteByte(',')
		}
		appendQuoted(b, key)
		b.WriteByte(':')
		if !appendValue(b, obj[key], depth+1) {
			return false
		}
	}
	b.WriteByte('}')
	return true
}

func appendList(b *strings.Builder, list []any, depth int) bool {
	if depth > 10 {
		return false
	}
	b.WriteByte('[')
	for i, item := range list {
		if i != 0 {
			b.WriteByte(',')
		}
		if !appendValue(b, item, depth+1) {
			return false
		}
	}
	b.WriteByte(']')
	return true
}

func pythonFloat(v float64) string {
	format := byte('f')
	if abs := math.Abs(v); abs != 0 && (abs < 1e-4 || abs >= 1e16) {
		format = 'e'
	}
	s := strconv.FormatFloat(v, format, -1, 64)
	if format == 'f' && !strings.Contains(s, ".") {
		return s + ".0"
	}
	return s
}

func appendQuoted(b *strings.Builder, value string) {
	b.WriteByte('"')
	for _, r := range value {
		switch r {
		case '"', '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		default:
			switch {
			case r >= 32 && r < 127:
				b.WriteRune(r)
			case r <= 0xffff:
				fmt.Fprintf(b, `\u%04x`, r)
			default:
				hi, lo := utf16.EncodeRune(r)
				fmt.Fprintf(b, `\u%04x\u%04x`, hi, lo)
			}
		}
	}
	b.WriteByte('"')
}
