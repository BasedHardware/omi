package rules

import (
	"slices"
	"strconv"
	"strings"
)

const (
	lowerHex = "0123456789abcdef"
	// replacement is U+FFFD, what Python puts in place of bytes that are not UTF-8.
	replacement = "\uFFFD"
)

// CallbackPage is auth_callback.html rendered as Jinja renders it for Python
// (routers/auth.py:496-505): the redirect URL HTML-escaped in the manual link, and the code,
// state and redirect URL as script-safe JSON strings. Python never passes an error.
func CallbackPage(code, state, redirectURL string) string {
	return callbackHead + HTMLEscape(redirectURL) +
		callbackAfterHref + JSString(code) +
		callbackAfterCode + JSString(state) +
		callbackAfterState + JSString("") +
		callbackAfterError + JSString(redirectURL) +
		callbackTail
}

// LinkExpiredPage is auth_link_expired.html, which has no expressions.
func LinkExpiredPage() string { return linkExpiredPage }

// HTMLEscape is markupsafe.escape, which Jinja's autoescape applies.
func HTMLEscape(s string) string {
	var b strings.Builder
	for i := range len(s) {
		switch c := s[i]; c {
		case '&':
			b.WriteString("&amp;")
		case '<':
			b.WriteString("&lt;")
		case '>':
			b.WriteString("&gt;")
		case '\'':
			b.WriteString("&#39;")
		case '"':
			b.WriteString("&#34;")
		default:
			b.WriteByte(c)
		}
	}
	return b.String()
}

// JSString is Jinja's tojson filter for a string: PyJSON, then "<", ">", "&" and "'" as \u
// escapes so the literal is safe inside a script element.
func JSString(s string) string {
	return scriptSafe().Replace(PyJSON(s))
}

func scriptSafe() *strings.Replacer {
	return strings.NewReplacer("<", `\u003c`, ">", `\u003e`, "&", `\u0026`, "'", `\u0027`)
}

// PyJSON is Python's json.dumps of a string with its defaults (ensure_ascii): printable
// ASCII as it is, the short escapes, and everything else as \uXXXX in lower-case hex.
func PyJSON(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			writeJSRune(&b, r)
		}
	}
	b.WriteByte('"')
	return b.String()
}

func writeJSRune(b *strings.Builder, r rune) {
	switch {
	case r >= 0x20 && r <= 0x7e:
		b.WriteRune(r)
	case r > 0xffff:
		// Python escapes a character outside the basic plane as a UTF-16 surrogate pair.
		v := r - 0x10000
		writeUnicodeEscape(b, 0xd800+(v>>10))
		writeUnicodeEscape(b, 0xdc00+(v&0x3ff))
	default:
		writeUnicodeEscape(b, r)
	}
}

// writeUnicodeEscape writes one UTF-16 code unit, 0 to 0xffff, as four hex digits.
func writeUnicodeEscape(b *strings.Builder, v rune) {
	b.WriteString(`\u`)
	b.WriteByte(lowerHex[(v>>12)&0x0f])
	b.WriteByte(lowerHex[(v>>8)&0x0f])
	b.WriteByte(lowerHex[(v>>4)&0x0f])
	b.WriteByte(lowerHex[v&0x0f])
}

// Form is a decoded application/x-www-form-urlencoded body.
type Form struct{ pairs [][2]string }

// ParseForm decodes a urlencoded body: pairs split on "&", "+" as a space, %XX decoded, a
// malformed escape kept as written, and invalid UTF-8 replaced.
func ParseForm(body string) Form {
	var f Form
	for part := range strings.SplitSeq(body, "&") {
		if part == "" {
			continue
		}
		name, value, _ := strings.Cut(part, "=")
		f.pairs = append(f.pairs, [2]string{unquotePlus(name), unquotePlus(value)})
	}
	return f
}

// Last returns the last value sent for name, as Starlette's form multidict does. FastAPI
// treats an empty form value as an absent field, so an empty value reports false.
func (f Form) Last(name string) (string, bool) {
	for _, pair := range slices.Backward(f.pairs) {
		if pair[0] == name {
			return pair[1], pair[1] != ""
		}
	}
	return "", false
}

func unquotePlus(s string) string {
	if !strings.ContainsAny(s, "+%") {
		return strings.ToValidUTF8(s, replacement)
	}
	out := make([]byte, 0, len(s))
	for i := 0; i < len(s); i++ {
		switch {
		case s[i] == '+':
			out = append(out, ' ')
		case s[i] == '%' && i+2 < len(s) && isHex(s[i+1]) && isHex(s[i+2]):
			v, err := strconv.ParseUint(s[i+1:i+3], 16, 8)
			if err != nil {
				out = append(out, s[i])
				continue
			}
			out = append(out, byte(v))
			i += 2
		default:
			out = append(out, s[i])
		}
	}
	return strings.ToValidUTF8(string(out), replacement)
}

func isHex(c byte) bool {
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')
}

// ParseBool reads a boolean the way pydantic does for a query or form string.
func ParseBool(s string) (value, ok bool) {
	switch strings.ToLower(s) {
	case "1", "true", "t", "yes", "y", "on":
		return true, true
	case "0", "false", "f", "no", "n", "off":
		return false, true
	}
	return false, false
}

// CookieValue returns the last value of the named cookie in a Cookie header, with
// surrounding double quotes removed.
func CookieValue(header, name string) (string, bool) {
	value, found := "", false
	for chunk := range strings.SplitSeq(header, ";") {
		key, val, ok := strings.Cut(chunk, "=")
		if !ok || strings.TrimSpace(key) != name {
			continue
		}
		val = strings.TrimSpace(val)
		if len(val) >= 2 && val[0] == '"' && val[len(val)-1] == '"' {
			val = val[1 : len(val)-1]
		}
		value, found = val, true
	}
	return value, found
}

// AcceptsHTML reports whether an Accept header lists text/html as a media type on its own,
// as Python checks before serving the expired-link page (routers/auth.py:377).
func AcceptsHTML(accept string) bool {
	for media := range strings.SplitSeq(strings.ToLower(accept), ",") {
		if strings.TrimSpace(media) == "text/html" {
			return true
		}
	}
	return false
}
