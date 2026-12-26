package pyvalue

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"unicode/utf16"
)

// AppendFloat uses json.dumps notation, including signed zero and the default
// non-finite literals. Callers that require finite numbers validate them first.
func AppendFloat(dst []byte, v float64) []byte {
	switch {
	case math.IsNaN(v):
		return append(dst, "NaN"...)
	case math.IsInf(v, 1):
		return append(dst, "Infinity"...)
	case math.IsInf(v, -1):
		return append(dst, "-Infinity"...)
	case v != 0 && (math.Abs(v) < 1e-4 || math.Abs(v) >= 1e16):
		return strconv.AppendFloat(dst, v, 'e', -1, 64)
	}
	start := len(dst)
	dst = strconv.AppendFloat(dst, v, 'f', -1, 64)
	if !bytes.ContainsRune(dst[start:], '.') {
		dst = append(dst, '.', '0')
	}
	return dst
}

// Float returns the JSON token for a Python float.
func Float(v float64) string {
	var buf [32]byte
	return string(AppendFloat(buf[:0], v))
}

func appendEscape(dst []byte, r rune) []byte {
	if r <= 0xffff {
		return fmt.Appendf(dst, "\\u%04x", r)
	}
	hi, lo := utf16.EncodeRune(r)
	return fmt.Appendf(dst, "\\u%04x\\u%04x", hi, lo)
}

// AppendString quotes a string using json.dumps with ensure_ascii=True.
func AppendString(dst []byte, value string) []byte {
	dst = append(dst, '"')
	for _, r := range value {
		switch r {
		case '"', '\\':
			dst = append(dst, '\\', byte(r))
		case '\b':
			dst = append(dst, '\\', 'b')
		case '\f':
			dst = append(dst, '\\', 'f')
		case '\n':
			dst = append(dst, '\\', 'n')
		case '\r':
			dst = append(dst, '\\', 'r')
		case '\t':
			dst = append(dst, '\\', 't')
		default:
			if r >= 32 && r < 127 {
				dst = append(dst, byte(r))
			} else {
				dst = appendEscape(dst, r)
			}
		}
	}
	return append(dst, '"')
}

// WriteString writes one ASCII-escaped JSON string into b.
func WriteString(b *bytes.Buffer, value string) {
	b.Grow(len(value) + 2)
	b.Write(AppendString(b.AvailableBuffer(), value))
}

// CompactJSON encodes already normalized values with no spaces, literal HTML
// characters and ASCII escapes. Use json.Number for Python float tokens.
func CompactJSON(value any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(value); err != nil {
		return nil, err
	}
	raw := buf.Bytes()[:buf.Len()-1]
	for i, c := range raw {
		if c < 127 {
			continue
		}
		dst := make([]byte, 0, len(raw))
		dst = append(dst, raw[:i]...)
		for _, r := range string(raw[i:]) {
			if r >= 0 && r < 127 {
				dst = append(dst, byte(r))
			} else {
				dst = appendEscape(dst, r)
			}
		}
		return dst, nil
	}
	return raw, nil
}
