package rules

import (
	"strings"
	"unicode"
)

// number is one integer component of a version, kept as text so that no input can overflow:
// digits has no leading zero (zero is "0").
type number struct {
	negative bool
	digits   string
}

func (n number) compare(o number) int {
	if n.negative != o.negative {
		if n.negative {
			return -1
		}
		return 1
	}
	c := 0
	switch {
	case len(n.digits) != len(o.digits):
		c = len(n.digits) - len(o.digits)
	default:
		c = strings.Compare(n.digits, o.digits)
	}
	if n.negative {
		return -c
	}
	return c
}

// Version is a parsed firmware version: at least three components.
type Version struct{ parts []number }

// Compare orders versions as Python orders tuples of integers: by the first differing
// component, and a version that is a prefix of another is the smaller one.
func (v Version) Compare(o Version) int {
	for i := 0; i < len(v.parts) && i < len(o.parts); i++ {
		if c := v.parts[i].compare(o.parts[i]); c != 0 {
			return c
		}
	}
	return len(v.parts) - len(o.parts)
}

// ParseFirmwareVersion reads "v1.2.3", "1.2" (padded to 1.2.0) or "1.2.3+build". It returns
// false for an empty or unreadable string. Callers must treat false as "version unknown",
// never as 0.0.0: an unknown current version would make every release look newer.
func ParseFirmwareVersion(raw string) (Version, bool) {
	cleaned := trimPy(strings.ReplaceAll(raw, "\x00", ""))
	if cleaned == "" {
		return Version{}, false
	}
	if cleaned[0] == 'v' || cleaned[0] == 'V' {
		cleaned = cleaned[1:]
	}
	core, build, hasBuild := strings.Cut(cleaned, "+")
	if hasBuild && (!strictSemverCore(core) || !buildMetadata(build)) {
		return Version{}, false
	}
	var parts []number
	for field := range strings.SplitSeq(core, ".") {
		n, ok := pyInt(field)
		if !ok {
			return Version{}, false
		}
		parts = append(parts, n)
	}
	for len(parts) < 3 {
		parts = append(parts, number{digits: "0"})
	}
	return Version{parts: parts}, true
}

// strictSemverCore matches (0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}.
func strictSemverCore(s string) bool {
	fields := strings.Split(s, ".")
	if len(fields) != 3 {
		return false
	}
	for _, field := range fields {
		if field == "" || asciiDigits(field) != len(field) || (len(field) > 1 && field[0] == '0') {
			return false
		}
	}
	return true
}

// buildMetadata matches [0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*.
func buildMetadata(s string) bool {
	for field := range strings.SplitSeq(s, ".") {
		if field == "" {
			return false
		}
		for i := range len(field) {
			c := field[i]
			alnum := (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
			if !alnum && c != '-' {
				return false
			}
		}
	}
	return true
}

// pyInt is Python's int(str): surrounding whitespace, one optional sign, decimal digits of
// any script, and single underscores between digits.
func pyInt(s string) (number, bool) {
	s = trimPy(s)
	negative := strings.HasPrefix(s, "-")
	if negative || strings.HasPrefix(s, "+") {
		s = s[1:]
	}
	digits := make([]byte, 0, len(s))
	separator := true
	for _, r := range s {
		if r == '_' {
			if separator {
				return number{}, false
			}
			separator = true
			continue
		}
		d, ok := digitValue(r)
		if !ok {
			return number{}, false
		}
		digits = append(digits, d)
		separator = false
	}
	if separator {
		return number{}, false
	}
	text := strings.TrimLeft(string(digits), "0")
	if text == "" {
		return number{digits: "0"}, true
	}
	return number{negative: negative, digits: text}, true
}

// digitValue returns the ASCII form of a decimal digit of any script. Unicode assigns decimal
// digits in runs of ten starting at zero, so the offset within a run is the value.
func digitValue(r rune) (byte, bool) {
	const ascii = "0123456789"
	if !unicode.IsDigit(r) {
		return 0, false
	}
	start := r
	for unicode.IsDigit(start - 1) {
		start--
	}
	return ascii[(r-start)%10], true
}

// Parts returns the components as decimal text, for tests and diagnostics.
func (v Version) Parts() []string {
	parts := make([]string, len(v.parts))
	for i, part := range v.parts {
		parts[i] = part.digits
		if part.negative {
			parts[i] = "-" + part.digits
		}
	}
	return parts
}
