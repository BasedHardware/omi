package rules_test

import (
	"maps"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

// The expected documents were written by the Twilio SDK (twilio 9.5.0, VoiceResponse and
// Dial) for the same inputs.
func TestTheTwiMLIsWhatTheTwilioSDKWrites(t *testing.T) {
	t.Parallel()
	const head = `<?xml version="1.0" encoding="UTF-8"?><Response>`
	for name, c := range map[string]struct{ got, want string }{
		"a sentence": {rules.Say(rules.SayNoDestination),
			head + `<Say>No destination number provided. Goodbye.</Say></Response>`},
		"a dial with a time limit": {rules.Dial("+15550100001", "+15550100002", 300),
			head + `<Dial callerId="+15550100001" timeLimit="300"><Number>+15550100002</Number></Dial></Response>`},
		"a dial without one": {rules.Dial("+15550100001", "+15550100002", 0),
			head + `<Dial callerId="+15550100001"><Number>+15550100002</Number></Dial></Response>`},
		"a caller id is escaped as an attribute": {rules.Dial(`+1<&>"'x`, "+15550100002", 5),
			head + `<Dial callerId="+1&lt;&amp;&gt;&quot;'x" timeLimit="5"><Number>+15550100002</Number></Dial></Response>`},
		"text is escaped": {rules.Say("a<b & c>d"), head + `<Say>a&lt;b &amp; c&gt;d</Say></Response>`},
	} {
		if c.got != c.want {
			t.Errorf("%s:\n got %s\nwant %s", name, c.got, c.want)
		}
	}
	for _, sentence := range []string{rules.SayNoCallerID, rules.SayBadDestination, rules.SayLimitReached,
		rules.SayDestinationBlocked, rules.SayCallerUnverified} {
		if rules.Say(sentence) != head+"<Say>"+sentence+"</Say></Response>" {
			t.Errorf("sentence %q is spoken as written", sentence)
		}
	}
}

func TestAFormKeepsTheLastValueOfAFieldAndDecodesPlusAndPercent(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		body string
		want map[string]string
	}{
		"what Twilio posts": {"To=%2B15550100002&From=client%3Auid-test-1&CallSid=CA1",
			map[string]string{"To": "+15550100002", "From": "client:uid-test-1", "CallSid": "CA1"}},
		"a plus is a space":                     {"a=x+y", map[string]string{"a": "x y"}},
		"a repeated field keeps the last":       {"a=1&a=2", map[string]string{"a": "2"}},
		"a field with no equals is empty":       {"a&b=1", map[string]string{"a": "", "b": "1"}},
		"a malformed escape is kept":            {"a=%zz%4", map[string]string{"a": "%zz%4"}},
		"an escape at the very end decodes":     {"a=%41", map[string]string{"a": "A"}},
		"bytes that are not UTF-8 are replaced": {"a=%ff", map[string]string{"a": "\uFFFD"}},
		"an empty body has no fields":           {"", map[string]string{}},
		"empty pairs are skipped":               {"&&a=1&", map[string]string{"a": "1"}},
	} {
		if got := rules.Form([]byte(c.body)); !maps.Equal(got, c.want) {
			t.Errorf("%s: Form = %v", name, got)
		}
	}
}

func TestANumberRequestIsAnObjectWithAStringPhoneNumber(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		body, number, kind string
		loc                int
	}{
		"a number":                         {`{"phone_number":"+15550100001"}`, "+15550100001", "", 0},
		"extra fields are ignored":         {`{"phone_number":" x ","other":1}`, " x ", "", 0},
		"an empty body is a missing body":  {``, "", rules.TypeMissing, 1},
		"whitespace alone is invalid JSON": {"  ", "", rules.TypeJSONInvalid, 1},
		"non-JSON space around an object":  {"\u00a0{\"phone_number\":\"+12\"}", "", rules.TypeJSONInvalid, 1},
		"text that is not JSON":            {`{"phone_number":`, "", rules.TypeJSONInvalid, 1},
		"a list is not an object":          {`["+15550100001"]`, "", rules.TypeNotObject, 1},
		"a null body is a missing body":    {`null`, "", rules.TypeMissing, 1},
		"text is not an object":            {`"x"`, "", rules.TypeNotObject, 1},
		"a missing field":                  {`{}`, "", rules.TypeMissing, 2},
		"a number that is not text":        {`{"phone_number":15550100001}`, "", rules.TypeString, 2},
		"a null number":                    {`{"phone_number":null}`, "", rules.TypeString, 2},
	} {
		number, violations := rules.NumberRequest([]byte(c.body))
		switch {
		case c.kind == "" && (len(violations) != 0 || number != c.number):
			t.Errorf("%s: got %q, %v", name, number, violations)
		case c.kind != "" && (len(violations) != 1 || violations[0].Type != c.kind || len(violations[0].Loc) != c.loc):
			t.Errorf("%s: violations = %v", name, violations)
		}
	}
}
