package storedcodec

import (
	"bytes"
	"encoding/base64"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// This file holds the cases where Python's decoders accept more than Go's. Go never guesses
// there: when Python's answer could differ from Go's, the result is ErrUnprovable.

// maxDepth is the deepest JSON nesting served. Python 3.11's json.loads raises RecursionError
// near 1000 levels, minus the request's own stack; below 500 it decodes (measured locally on
// the backend venv's Python 3.11.15: 900 decodes, 1000 raises).
const maxDepth = 500

// decrypt is utils/encryption.py:decrypt: on any failure it returns its input unchanged.
//
// Python decodes base64 leniently (b64decode without validate): it drops characters outside the
// alphabet and stops at padding. When the strict decoding fails, Go tries every decoding
// Python's could produce; if one of them authenticates, Python may have decrypted what Go
// cannot reproduce exactly, so the result is ErrUnprovable. Otherwise Python also fails, since
// AES-GCM authenticates nothing else.
func decrypt(c crypt.Codec, owner, envelope string) (string, error) {
	if envelope == "" {
		return envelope, nil
	}
	if _, err := base64.StdEncoding.Strict().DecodeString(envelope); err == nil {
		// A failed open is Python's fallback, not an error: the envelope is returned as is.
		if plain, openErr := c.Open(owner, envelope); openErr == nil && utf8.Valid(plain) {
			return string(plain), nil
		}
		return envelope, nil
	}
	for _, candidate := range lenientCandidates(envelope) {
		if plain, err := c.Open(owner, base64.StdEncoding.EncodeToString(candidate)); err == nil && utf8.Valid(plain) {
			return "", ErrUnprovable
		}
	}
	return envelope, nil
}

// lenientCandidates are the byte strings Python's b64decode can return for s: the alphabet
// characters of s, cut at any padding character or at the end.
func lenientCandidates(s string) [][]byte {
	var data []byte
	cuts := []int{}
	for i := 0; i < len(s); i++ {
		switch ch := s[i]; {
		case ch == '=':
			cuts = append(cuts, len(data))
		case ch >= 'A' && ch <= 'Z', ch >= 'a' && ch <= 'z', ch >= '0' && ch <= '9', ch == '+', ch == '/':
			data = append(data, ch)
		}
	}
	cuts = append(cuts, len(data))
	var out [][]byte
	for _, n := range cuts {
		if b, err := base64.RawStdEncoding.DecodeString(string(data[:n])); err == nil {
			out = append(out, b)
		}
	}
	return out
}

// tooDeep reports nesting beyond maxDepth outside strings.
func tooDeep(data []byte) bool {
	depth := 0
	inString, escaped := false, false
	for _, ch := range data {
		switch {
		case inString && escaped:
			escaped = false
		case inString && ch == '\\':
			escaped = true
		case ch == '"':
			inString = !inString
		case inString:
		case ch == '[' || ch == '{':
			depth++
			if depth > maxDepth {
				return true
			}
		case ch == ']' || ch == '}':
			depth--
		}
	}
	return false
}

// pythonOnlyJSON reports whether data decodes once the literals NaN, Infinity and -Infinity,
// which Python's json.loads accepts and Go's does not, are read as numbers. A literal Python
// would reject too ("-NaN") also counts, which only errs toward refusing.
func pythonOnlyJSON(data []byte) bool {
	var out []byte
	replaced, inString, escaped := false, false, false
	for i := 0; i < len(data); i++ {
		ch := data[i]
		if !inString {
			if lit := nonFinite(data[i:]); lit > 0 {
				out, replaced = append(out, '0'), true
				i += lit - 1
				continue
			}
		}
		switch {
		case inString && escaped:
			escaped = false
		case inString && ch == '\\':
			escaped = true
		case ch == '"':
			inString = !inString
		}
		out = append(out, ch)
	}
	if !replaced {
		return false
	}
	_, err := decodeJSON(out)
	return err == nil
}

func nonFinite(b []byte) int {
	for _, lit := range []string{"-Infinity", "Infinity", "NaN"} {
		if bytes.HasPrefix(b, []byte(lit)) {
			return len(lit)
		}
	}
	return 0
}

// loneSurrogate reports, in JSON that already decoded, a \u escape of an unpaired UTF-16
// surrogate: Python keeps it in the string, Go replaces it with U+FFFD.
func loneSurrogate(data []byte) bool {
	pendingHigh := false
	for i := 0; i < len(data); i++ {
		r := rune(-1)
		if data[i] == '\\' && i+1 < len(data) {
			if data[i+1] == 'u' && i+6 <= len(data) {
				r, _ = hex4(data[i+2 : i+6])
				i += 5
			} else {
				i++
			}
		}
		isHigh := r >= 0xd800 && r < 0xdc00
		isLow := r >= 0xdc00 && r < 0xe000
		if pendingHigh != isLow {
			return true
		}
		pendingHigh = isHigh
	}
	return pendingHigh
}

func hex4(b []byte) (rune, bool) {
	var r rune
	for _, ch := range b {
		d, ok := hexDigit(ch)
		if !ok {
			return 0, false
		}
		r = r<<4 | rune(d)
	}
	return r, true
}
