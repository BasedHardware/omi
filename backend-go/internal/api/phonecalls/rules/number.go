// Package rules holds the phone-calls unit's decisions as pure functions: who may use the
// feature, what a phone number must look like, who holds the claim on a number being
// verified, how a verified number is recorded, and what TwiML answers a call. They take
// values and return values; nothing here reads a clock, a store or the network.
package rules

import (
	"strings"
	"unicode"
)

// isPythonSpace reports whether Python's str.strip and the \s class treat r as whitespace:
// Unicode white space plus the four information separators.
func isPythonSpace(r rune) bool {
	return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
}

// Strip is Python's str.strip(): leading and trailing whitespace removed.
func Strip(s string) string { return strings.TrimFunc(s, isPythonSpace) }

// IsE164 is the route's E.164 test, ^\+[1-9]\d{1,14}$ as Python matches it on a str: a plus
// sign, one ASCII digit from 1 to 9, then 1 to 14 decimal digits of any script.
func IsE164(number string) bool {
	runes := []rune(number)
	if len(runes) < 3 || len(runes) > 16 || runes[0] != '+' || runes[1] < '1' || runes[1] > '9' {
		return false
	}
	for _, r := range runes[2:] {
		if !unicode.IsDigit(r) {
			return false
		}
	}
	return true
}

// Clean removes what a person types into a phone number besides its digits: whitespace,
// hyphens, parentheses and dots (Python's [\s\-\(\).]+ replaced by nothing).
func Clean(number string) string {
	return strings.Map(func(r rune) rune {
		if isPythonSpace(r) || r == '-' || r == '(' || r == ')' || r == '.' {
			return -1
		}
		return r
	}, number)
}

// Identity is the user id inside the caller identity Twilio sends as From: the SDK
// identity with every "client:" removed.
func Identity(from string) string { return strings.ReplaceAll(from, "client:", "") }

// dialPrefixes maps a dial prefix to the countries that share it, in Python's order. The
// first prefix a number starts with decides.
func dialPrefixes() []struct {
	prefix    string
	countries []string
} {
	return []struct {
		prefix    string
		countries []string
	}{
		{"+1", []string{"US", "CA"}}, {"+44", []string{"GB"}}, {"+61", []string{"AU"}}, {"+64", []string{"NZ"}},
		{"+33", []string{"FR"}}, {"+49", []string{"DE"}}, {"+34", []string{"ES"}}, {"+39", []string{"IT"}},
		{"+31", []string{"NL"}}, {"+46", []string{"SE"}}, {"+47", []string{"NO"}}, {"+45", []string{"DK"}},
		{"+358", []string{"FI"}}, {"+353", []string{"IE"}}, {"+41", []string{"CH"}}, {"+43", []string{"AT"}},
		{"+32", []string{"BE"}}, {"+351", []string{"PT"}}, {"+81", []string{"JP"}}, {"+82", []string{"KR"}},
	}
}

// Countries returns the ISO codes that share the number's dial prefix, or nil when the
// prefix is not one the free plan knows.
func Countries(number string) []string {
	for _, known := range dialPrefixes() {
		if strings.HasPrefix(number, known.prefix) {
			return known.countries
		}
	}
	return nil
}
