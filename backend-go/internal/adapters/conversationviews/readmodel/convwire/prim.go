package convwire

import (
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// pyTime is a validated Python datetime. A naive one keeps its wall fields in t (UTC).
type pyTime struct {
	t     time.Time
	naive bool
}

// awareTime validates a Go time.Time as the aware datetime Python holds.
func awareTime(t time.Time) (pyTime, error) {
	if t.Year() < 1 || t.Year() > 9999 {
		return pyTime{}, unproven("datetime year %d outside Python's range", t.Year())
	}
	if _, offset := t.Zone(); offset%60 != 0 {
		return pyTime{}, unproven("datetime offset with seconds")
	}
	return pyTime{t: t}, nil
}

// format writes Pydantic's JSON datetime: microseconds only when nonzero, "Z" for a zero offset.
func (p pyTime) format() string {
	t := p.t
	var b strings.Builder
	fmt.Fprintf(&b, "%04d-%02d-%02dT%02d:%02d:%02d", t.Year(), t.Month(), t.Day(), t.Hour(), t.Minute(), t.Second())
	if us := t.Nanosecond() / 1000; us != 0 {
		fmt.Fprintf(&b, ".%06d", us)
	}
	if p.naive {
		return b.String()
	}
	_, offset := t.Zone()
	if offset == 0 {
		b.WriteByte('Z')
		return b.String()
	}
	sign := byte('+')
	if offset < 0 {
		sign, offset = '-', -offset
	}
	fmt.Fprintf(&b, "%c%02d:%02d", sign, offset/3600, offset%3600/60)
	return b.String()
}

// parseDatetime reads the ISO-8601 subset this package has proven against Pydantic:
// YYYY-MM-DD, then 'T', 't' or ' ', then HH:MM[:SS[.fraction]], then nothing (naive), Z, z,
// ±HH:MM or ±HHMM. Fractions past microseconds are truncated. Anything else is unproven.
func parseDatetime(s string) (pyTime, error) {
	if s == "" || ((s[0] < '0' || s[0] > '9') && s[0] != '+' && s[0] != '-') {
		return pyTime{}, invalid("datetime string %q", s) // Pydantic parses only digit- or sign-led text
	}
	if len(s) < 16 || s[4] != '-' || s[7] != '-' || (s[10] != 'T' && s[10] != 't' && s[10] != ' ') || s[13] != ':' {
		return pyTime{}, unproven("datetime string form %q", s)
	}
	second, micro, rest, ok := parseSeconds(s[16:])
	if !ok {
		return pyTime{}, unproven("datetime string form %q", s)
	}
	year, month, day := digits(s[0:4]), digits(s[5:7]), digits(s[8:10])
	hour, minute := digits(s[11:13]), digits(s[14:16])
	if year < 1 || month < 1 || month > 12 || day < 1 || day > daysIn(year, month) ||
		hour < 0 || hour > 23 || minute < 0 || minute > 59 || second < 0 || second > 59 || micro < 0 {
		return pyTime{}, invalid("datetime string %q out of range", s)
	}
	loc, naive, err := parseZone(rest)
	if err != nil {
		return pyTime{}, err
	}
	return pyTime{t: time.Date(year, time.Month(month), day, hour, minute, second, micro*1000, loc), naive: naive}, nil
}

// parseSeconds reads an optional ":SS[.fraction]" and answers the text after it.
func parseSeconds(rest string) (second, micro int, after string, ok bool) {
	if !strings.HasPrefix(rest, ":") {
		return 0, 0, rest, true
	}
	if len(rest) < 3 {
		return 0, 0, "", false
	}
	second, rest = digits(rest[1:3]), rest[3:]
	if !strings.HasPrefix(rest, ".") {
		return second, 0, rest, true
	}
	end := 1
	for end < len(rest) && rest[end] >= '0' && rest[end] <= '9' {
		end++
	}
	if end == 1 {
		return 0, 0, "", false
	}
	return second, digits((rest[1:end] + "000000")[:6]), rest[end:], true
}

// parseZone reads the offset suffix: none (naive), Z, z, ±HH:MM or ±HHMM.
func parseZone(rest string) (loc *time.Location, naive bool, err error) {
	switch {
	case rest == "":
		return time.UTC, true, nil
	case rest == "Z" || rest == "z":
		return time.UTC, false, nil
	case (len(rest) == 6 && rest[3] == ':') || len(rest) == 5:
	case len(rest) == 3 && (rest[0] == '+' || rest[0] == '-') && digits(rest[1:]) >= 0:
		return nil, false, invalid("hour-only datetime offset %q", rest) // Pydantic rejects it
	default:
		return nil, false, unproven("datetime offset %q", rest)
	}
	hh, mm := digits(rest[1:3]), digits(rest[len(rest)-2:])
	if (rest[0] != '+' && rest[0] != '-') || hh < 0 || mm < 0 || hh > 23 || mm > 59 {
		return nil, false, unproven("datetime offset %q", rest)
	}
	offset := hh*3600 + mm*60
	if rest[0] == '-' {
		offset = -offset
	}
	if offset == 0 {
		return time.UTC, false, nil
	}
	return time.FixedZone("", offset), false, nil
}

// digits parses an all-ASCII-digit string, or answers -1.
func digits(s string) int {
	n := 0
	for i := range len(s) {
		if s[i] < '0' || s[i] > '9' {
			return -1
		}
		n = n*10 + int(s[i]-'0')
	}
	return n
}

func daysIn(year, month int) int {
	return time.Date(year, time.Month(month)+1, 0, 0, 0, 0, 0, time.UTC).Day()
}

// formatFloat writes a float as pydantic-core's JSON serializer does (serde_json with ryu's
// shortest digits and its "pretty" layout); NaN and infinities serialize as null.
func formatFloat(f float64) (string, bool) {
	if f != f || f > maxFloat || f < -maxFloat {
		return "", false
	}
	sign := ""
	if f < 0 || (f == 0 && 1/f < 0) {
		sign, f = "-", -f
	}
	if f == 0 {
		return sign + "0.0", true
	}
	e := strconv.FormatFloat(f, 'e', -1, 64) // d.dddde±XX
	mant, expText, found := strings.Cut(e, "e")
	exp, err := strconv.Atoi(expText)
	if !found || err != nil {
		return "", false
	}
	ds := strings.Replace(mant, ".", "", 1)
	n := len(ds)
	kk := exp + 1 // position of the decimal point after the first kk digits
	k := kk - n   // power of ten of the integer mantissa
	var out string
	switch {
	case k >= 0 && kk <= 16:
		out = ds + strings.Repeat("0", k) + ".0"
	case kk > 0 && kk <= 16:
		out = ds[:kk] + "." + ds[kk:]
	case kk > -5 && kk <= 0:
		out = "0." + strings.Repeat("0", -kk) + ds
	case n == 1:
		out = ds + "e" + strconv.Itoa(kk-1)
	default:
		out = ds[:1] + "." + ds[1:] + "e" + strconv.Itoa(kk-1)
	}
	return sign + out, true
}

const maxFloat = 1.7976931348623157e308

// pyFloats rewrites every float in a serialized tree as Python's json.dumps writes it
// (float.__repr__): the same shortest digits as formatFloat, but exponent notation below 1e-4
// and from 1e16, with a sign and at least two exponent digits. Integers carry no '.' or 'e'.
func pyFloats(v any) any {
	switch x := v.(type) {
	case jnum:
		if !strings.ContainsAny(string(x), ".e") {
			return x
		}
		f, err := strconv.ParseFloat(string(x), 64)
		if abs := math.Abs(f); err != nil || abs == 0 || (abs >= 1e-4 && abs < 1e16) {
			return x
		}
		return jnum(strconv.FormatFloat(f, 'e', -1, 64))
	case *jobj:
		for _, key := range x.keys {
			x.vals[key] = pyFloats(x.vals[key])
		}
	case []any:
		for i, item := range x {
			x[i] = pyFloats(item)
		}
	}
	return v
}

// isPySpace is Python's str.isspace for one code point.
func isPySpace(r rune) bool {
	switch r {
	case ' ', '\t', '\n', '\v', '\f', '\r', 0x1c, 0x1d, 0x1e, 0x1f, 0x85, 0xa0, 0x1680, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000:
		return true
	}
	return r >= 0x2000 && r <= 0x200a
}

// pyStrip is Python's str.strip() with no arguments.
func pyStrip(s string) string {
	return strings.TrimFunc(s, isPySpace)
}

// pyLen is Python's len() of a str: code points.
func pyLen(s string) int {
	return utf8.RuneCountInString(s)
}

// pyInt is Python's int(str) for ASCII input: surrounding whitespace, one sign, and digits with
// single underscores between them. ok is false where Python raises ValueError; err is set for
// input this package has not proven (non-ASCII, or past int64).
func pyInt(s string) (value int64, ok bool, err error) {
	s = pyStrip(s)
	for i := range len(s) {
		if s[i] >= utf8.RuneSelf {
			return 0, false, unproven("non-ASCII integer text")
		}
	}
	sign := ""
	if s != "" && (s[0] == '+' || s[0] == '-') {
		sign, s = s[:1], s[1:]
	}
	if s == "" {
		return 0, false, nil
	}
	clean := make([]byte, 0, len(s))
	for i := range len(s) {
		switch c := s[i]; {
		case c == '_':
			if i == 0 || i == len(s)-1 || s[i-1] == '_' {
				return 0, false, nil
			}
		case c >= '0' && c <= '9':
			clean = append(clean, c)
		default:
			return 0, false, nil
		}
	}
	v, convErr := strconv.ParseInt(sign+string(clean), 10, 64)
	if convErr != nil {
		return 0, false, unproven("integer text past int64")
	}
	return v, true, nil
}

// writeString appends a JSON string as serde_json escapes it: quote, backslash and control
// characters only; everything else, DEL and U+2028 included, is written raw.
func writeString(b *strings.Builder, s string) {
	const hex = "0123456789abcdef"
	b.WriteByte('"')
	for i := range len(s) {
		c := s[i]
		switch c {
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
			if c < 0x20 {
				b.WriteString(`\u00`)
				b.WriteByte(hex[c>>4])
				b.WriteByte(hex[c&0xf])
				continue
			}
			b.WriteByte(c)
		}
	}
	b.WriteByte('"')
}
