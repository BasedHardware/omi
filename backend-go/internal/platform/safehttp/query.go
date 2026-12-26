package safehttp

import (
	"net/url"
	"strconv"
	"strings"
	"unicode/utf8"
)

// QueryParam is one name and value appended to a query.
type QueryParam struct{ Name, Value string }

// AppendQueryParams mirrors Python's _append_query_params (backend/utils/webhooks.py):
// parse_qsl(keep_blank_values=True) of the existing query, drop every key being set, then
// urlencode the rest followed by params in order. Repeated keys, blank values and bare flags
// keep their order; malformed escapes stay literal and invalid UTF-8 becomes U+FFFD, as
// Python decodes them.
func AppendQueryParams(query string, params ...QueryParam) string {
	replaced := make(map[string]bool, len(params))
	for _, p := range params {
		replaced[p.Name] = true
	}
	var parts []string
	for part := range strings.SplitSeq(query, "&") {
		if part == "" {
			continue
		}
		name, value, _ := strings.Cut(part, "=")
		name = decodeQueryField(name)
		if !replaced[name] {
			parts = append(parts, url.QueryEscape(name)+"="+url.QueryEscape(decodeQueryField(value)))
		}
	}
	for _, p := range params {
		parts = append(parts, url.QueryEscape(p.Name)+"="+url.QueryEscape(p.Value))
	}
	return strings.Join(parts, "&")
}

func decodeQueryField(field string) string {
	// Python keeps malformed percent escapes literal before re-encoding them.
	var decoded strings.Builder
	for field != "" {
		switch {
		case field[0] == '+':
			decoded.WriteByte(' ')
		case field[0] == '%' && len(field) >= 3:
			if value, err := strconv.ParseUint(field[1:3], 16, 8); err == nil {
				decoded.WriteByte(byte(value))
				field = field[3:]
				continue
			}
			decoded.WriteByte('%')
		default:
			decoded.WriteByte(field[0])
		}
		field = field[1:]
	}
	return replaceInvalidQueryUTF8(decoded.String())
}

// Python emits one replacement per invalid UTF-8 subsequence. When a valid
// leading prefix is cut short, consume the prefix and leave the next byte.
func replaceInvalidQueryUTF8(field string) string {
	if utf8.ValidString(field) {
		return field
	}
	var decoded strings.Builder
	for field != "" {
		width := 1
		for width < len(field) && !utf8.FullRuneInString(field[:width]) {
			width++
		}
		r, size := utf8.DecodeRuneInString(field[:width])
		if r == utf8.RuneError && size == 1 {
			size = width
			if utf8.FullRuneInString(field[:width]) {
				size = max(1, width-1)
			}
		}
		decoded.WriteRune(r)
		field = field[size:]
	}
	return decoded.String()
}
