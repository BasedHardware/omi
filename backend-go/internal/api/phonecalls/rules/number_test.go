package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

func TestStripRemovesWhatPythonsStripRemoves(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct{ in, want string }{
		"spaces and tabs go":                          {" \t+15550100001\n", "+15550100001"},
		"the information separators go":               {"\x1c+15550100001\x1f", "+15550100001"},
		"a no-break space goes":                       {"\u00a0+15550100001\u3000", "+15550100001"},
		"a zero width space is not whitespace":        {" +1555\u200b ", "+1555\u200b"},
		"inner whitespace stays":                      {" +1 555 ", "+1 555"},
		"an empty string stays empty":                 {"", ""},
		"a string of whitespace becomes empty":        {" \t\r\n", ""},
		"nothing to strip returns the string as sent": {"+15550100001", "+15550100001"},
	} {
		if got := rules.Strip(c.in); got != c.want {
			t.Errorf("%s: Strip(%q) = %q, want %q", name, c.in, got, c.want)
		}
	}
}

func TestIsE164IsAPlusANonZeroDigitAndOneToFourteenMoreDigits(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		in   string
		want bool
	}{
		"a US number":                 {"+15550100001", true},
		"the shortest":                {"+12", true},
		"the longest, fifteen digits": {"+123456789012345", true},
		"sixteen digits is too long":  {"+1234567890123456", false},
		"one digit is too short":      {"+1", false},
		"no plus":                     {"15550100001", false},
		"a leading zero":              {"+05550100001", false},
		"a letter":                    {"+1555010000a", false},
		"a space inside":              {"+1555 0100001", false},
		"empty":                       {"", false},
		"digits of another script count as Python": {"+1٥550100002", true},
		"the first digit must be ASCII":            {"+٥550100002", false},
	} {
		if got := rules.IsE164(c.in); got != c.want {
			t.Errorf("%s: IsE164(%q) = %v, want %v", name, c.in, got, c.want)
		}
	}
}

func TestCleanDropsWhitespaceHyphensParenthesesAndDots(t *testing.T) {
	t.Parallel()
	// The expected value is Python's re.sub(r'[\s\-\(\).]+', '', ...) of the same input.
	if got := rules.Clean("+1 (555) 010-0002.\x1c\u00a0x"); got != "+15550100002x" {
		t.Fatalf("Clean = %q", got)
	}
}

func TestIdentityIsTheCallerWithoutTheClientPrefix(t *testing.T) {
	t.Parallel()
	for in, want := range map[string]string{"client:uid-test-1": "uid-test-1", "uid-test-1": "uid-test-1",
		"client:client:u": "u", "": ""} {
		if got := rules.Identity(in); got != want {
			t.Errorf("Identity(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestCountriesAreThoseSharingTheFirstMatchingDialPrefix(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		in   string
		want []string
	}{
		"plus one is the US and Canada":        {"+15550100001", []string{"US", "CA"}},
		"plus forty-four is Great Britain":     {"+442079460000", []string{"GB"}},
		"Finland has a three digit prefix":     {"+358401234567", []string{"FI"}},
		"an unlisted prefix is unknown":        {"+97150000000", nil},
		"a number without a plus is unknown":   {"15550100001", nil},
		"the empty string is unknown":          {"", nil},
		"plus three five one is Portugal":      {"+351210000000", []string{"PT"}},
		"plus three five three is Ireland":     {"+35312345678", []string{"IE"}},
		"plus three is not a prefix by itself": {"+3", nil},
	} {
		if got := rules.Countries(c.in); !slices.Equal(got, c.want) {
			t.Errorf("%s: Countries(%q) = %v, want %v", name, c.in, got, c.want)
		}
	}
}
