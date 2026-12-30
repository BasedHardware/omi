package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
)

func TestRedirectURIRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		in    string
		cause rules.Cause // zero means accepted
	}{
		{"the mobile app scheme is accepted", "omi://auth/callback", 0},
		{"a scheme is matched without regard to case", "OMI://auth/callback", 0},
		{"the desktop scheme is accepted", "omi-computer://auth/callback", 0},
		{"the beta scheme is accepted", "omi-beta://auth/callback", 0},
		{"a named build's scheme is accepted", "omi-fix-rewind://auth/callback", 0},
		{"a longer word that starts with omi is refused", "omi2://auth/callback", rules.CauseRedirectScheme},
		{"a reverse-DNS scheme no app registers is refused", "com.omi.app://auth/callback", rules.CauseRedirectScheme},
		{"http on localhost with a port is accepted", "http://localhost:51000/callback", 0},
		{"http on 127.0.0.1 is accepted", "http://127.0.0.1:51000/callback", 0},
		{"http on the IPv6 loopback is accepted", "http://[::1]:51000/callback", 0},
		{"http on loopback with no path is accepted", "http://localhost", 0},
		{"an empty value is refused as missing", "", rules.CauseRedirectMissing},
		{"a value with no scheme is refused", "auth/callback", rules.CauseRedirectMalformed},
		{"https is refused even on loopback", "https://localhost/callback", rules.CauseRedirectScheme},
		{"a browser-executed scheme is refused", "javascript:alert(1)", rules.CauseRedirectScheme},
		{"a scheme outside the allow-list is refused", "example-unlisted://auth/callback", rules.CauseRedirectScheme},
		{"http to a host that is not loopback is refused", "http://example.test/callback", rules.CauseRedirectNotLoopback},
		{"http with a loopback name as a subdomain is refused", "http://localhost.example.test/cb", rules.CauseRedirectNotLoopback},
		{"http with a trailing-dot loopback name is refused", "http://localhost./cb", rules.CauseRedirectNotLoopback},
		{"http with userinfo before a loopback host is refused", "http://example.test@localhost/cb", rules.CauseRedirectNotLoopback},
		{"http with a password before a loopback host is refused", "http://user:pw@localhost/cb", rules.CauseRedirectNotLoopback},
		{"http with a port above 65535 is refused", "http://localhost:65536/cb", rules.CauseRedirectNotLoopback},
		{"http with an empty port is refused", "http://localhost:/cb", rules.CauseRedirectNotLoopback},
		{"http with a non-numeric port is refused", "http://localhost:80a/cb", rules.CauseRedirectNotLoopback},
		{"http without an authority is refused", "http:/localhost/cb", rules.CauseRedirectNotLoopback},
		{"a backslash anywhere is refused", "http://example.test\\@localhost/cb", rules.CauseRedirectMalformed},
		{"a space is refused", "omi://auth/call back", rules.CauseRedirectMalformed},
		{"leading whitespace is refused", " omi://auth/callback", rules.CauseRedirectMalformed},
		{"a newline inside the scheme is refused", "om\ni://auth/callback", rules.CauseRedirectMalformed},
		{"a control character is refused", "omi://auth/callback\x00", rules.CauseRedirectMalformed},
		{"a non-ASCII character is refused", "omi://auth/c\u00e4llback", rules.CauseRedirectMalformed},
		{"a custom scheme with an empty authority is refused", "omi:///auth/callback", rules.CauseRedirectMalformed},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, refusal := rules.ParseRedirectURI(tc.in, rules.DefaultSchemes())
			switch {
			case tc.cause == 0 && refusal != nil:
				t.Fatalf("refused: %s", refusal.Detail)
			case tc.cause == 0 && got.String() != tc.in:
				t.Fatalf("String() = %q, want the value as sent", got.String())
			case tc.cause != 0 && refusal == nil:
				t.Fatal("accepted")
			case tc.cause != 0 && refusal.Cause != tc.cause:
				t.Fatalf("cause %d (%s), want %d", refusal.Cause, refusal.Detail, tc.cause)
			}
		})
	}
}

func TestSchemeAllowListRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		names []string
		ok    bool
	}{
		{"custom app schemes are allowed", []string{"omi", "Omi-Fix-Rewind"}, true},
		{"an empty list is refused", nil, false},
		{"http cannot be allow-listed", []string{"omi", "http"}, false},
		{"https cannot be allow-listed", []string{"https"}, false},
		{"a browser-executed scheme cannot be allow-listed", []string{"javascript"}, false},
		{"a malformed scheme cannot be allow-listed", []string{"omi_x"}, false},
		{"a scheme with a colon cannot be allow-listed", []string{"omi:"}, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s, err := rules.NewSchemes(tc.names)
			if (err == nil) != tc.ok {
				t.Fatalf("err = %v, want ok=%v", err, tc.ok)
			}
			if tc.ok && s.Names()[0] != "omi" {
				t.Fatalf("names = %v", s.Names())
			}
		})
	}
	listed, err := rules.NewSchemes([]string{"Omi-Fix-Rewind"})
	if err != nil {
		t.Fatal(err)
	}
	if _, refusal := rules.ParseRedirectURI("omi-fix-rewind://auth/callback", listed); refusal != nil {
		t.Fatalf("a configured scheme is refused: %s", refusal.Detail)
	}
	if _, refusal := rules.ParseRedirectURI("omi://auth/callback", listed); refusal == nil {
		t.Fatal("a scheme left out of the configured list is accepted")
	}
}

func TestTTLRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		seconds int
		ok      bool
	}{
		{"the session lifetime is a lifetime", rules.SessionSeconds, true},
		{"the grant lifetime is a lifetime", rules.GrantSeconds, true},
		{"one second is a lifetime", 1, true},
		{"zero is not a lifetime", 0, false},
		{"a negative number is not a lifetime", -1, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ttl, ok := rules.NewTTL(tc.seconds)
			if ok != tc.ok || (ok && ttl.Seconds() != tc.seconds) || (!ok && ttl.Seconds() != 0) {
				t.Fatalf("NewTTL(%d) = %d, %v", tc.seconds, ttl.Seconds(), ok)
			}
		})
	}
}

func TestProviderRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name, in string
		want     rules.Provider
		ok       bool
	}{
		{"google is a provider", "google", rules.ProviderGoogle, true},
		{"apple is a provider", "apple", rules.ProviderApple, true},
		{"the name is case sensitive", "Google", 0, false},
		{"the Firebase provider id is not a name", "google.com", 0, false},
		{"an empty name is not a provider", "", 0, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, ok := rules.ParseProvider(tc.in)
			if got != tc.want || ok != tc.ok {
				t.Fatalf("ParseProvider(%q) = %d, %v", tc.in, got, ok)
			}
		})
	}
	for _, p := range rules.Providers() {
		back, ok := rules.ParseProvider(p.String())
		if !ok || back != p || p.ID() != p.String()+".com" || p.CallbackPath() != "/v1/auth/callback/"+p.String() {
			t.Errorf("provider %d does not round-trip", p)
		}
	}
	var none rules.Provider
	if none.String() != "" || none.ID() != "" || none.CallbackPath() != "" {
		t.Error("the zero provider has a name")
	}
}

func TestFormRules(t *testing.T) {
	t.Parallel()
	form := rules.ParseForm("code=a+b%2Bc&state=s1&state=s2&empty=&bad=%zz%4&name%5B%5D=x&&lone")
	cases := []struct {
		name, field, want string
		ok                bool
	}{
		{"a plus is a space and an escape is decoded", "code", "a b+c", true},
		{"the last of repeated fields wins", "state", "s2", true},
		{"an empty value is an absent field", "empty", "", false},
		{"a malformed escape is kept as written", "bad", "%zz%4", true},
		{"a field name is decoded too", "name[]", "x", true},
		{"a name with no value is absent", "lone", "", false},
		{"a field that was not sent is absent", "missing", "", false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, ok := form.Last(tc.field)
			if got != tc.want || ok != tc.ok {
				t.Fatalf("Last(%q) = %q, %v", tc.field, got, ok)
			}
		})
	}
	if got, _ := rules.ParseForm("v=%ff%C3%A9").Last("v"); got != "\ufffd\u00e9" {
		t.Errorf("invalid UTF-8 is not replaced: %q", got)
	}
}

func TestBoolRules(t *testing.T) {
	t.Parallel()
	for _, s := range []string{"1", "true", "TRUE", "t", "yes", "y", "on"} {
		if v, ok := rules.ParseBool(s); !v || !ok {
			t.Errorf("%q is not true", s)
		}
	}
	for _, s := range []string{"0", "false", "False", "f", "no", "n", "off"} {
		if v, ok := rules.ParseBool(s); v || !ok {
			t.Errorf("%q is not false", s)
		}
	}
	for _, s := range []string{"", "2", "maybe", " true"} {
		if _, ok := rules.ParseBool(s); ok {
			t.Errorf("%q parsed as a boolean", s)
		}
	}
}

func TestHeaderRules(t *testing.T) {
	t.Parallel()
	accepts := []struct {
		header string
		want   bool
	}{
		{"text/html", true},
		{"application/json, Text/HTML ", true},
		{"text/html;q=0.9", false}, // Python compares the whole media range
		{"application/json", false},
		{"", false},
		{"application/xhtml+xml,text/html,*/*", true},
	}
	for _, c := range accepts {
		if got := rules.AcceptsHTML(c.header); got != c.want {
			t.Errorf("AcceptsHTML(%q) = %v", c.header, got)
		}
	}
}

func TestQuoteRules(t *testing.T) {
	t.Parallel()
	cases := []struct{ name, in, safe, want string }{
		{"unreserved characters are kept", "Az09_.-~", "", "Az09_.-~"},
		{"a slash is kept only when it is safe", "a/b", "/", "a/b"},
		{"a slash is escaped when it is not safe", "a/b", "", "a%2Fb"},
		{"hex digits are upper case", "a b:c", "", "a%20b%3Ac"},
		{"non-ASCII is escaped per UTF-8 byte", "\u00e9", "", "%C3%A9"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Quote(tc.in, tc.safe); got != tc.want {
				t.Fatalf("Quote(%q, %q) = %q", tc.in, tc.safe, got)
			}
		})
	}
	if got := rules.QuotePlus("a b+c/d"); got != "a+b%2Bc%2Fd" {
		t.Errorf("QuotePlus = %q", got)
	}
}

func TestScriptStringEscapesWhatJSONLeavesToTheReader(t *testing.T) {
	t.Parallel()
	cases := []struct{ name, in, want string }{
		{"the replacement character is escaped like any non-ASCII", "\ufffd", `"\ufffd"`},
		{"bytes that are not UTF-8 become the replacement character", "a\xffb", `"a\ufffdb"`},
		{"a closing script tag cannot end the script", "</script>", `"\u003c/script\u003e"`},
		{"DEL is escaped", "\x7f", `"\u007f"`},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.JSString(tc.in); got != tc.want {
				t.Fatalf("JSString = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestAppleUserNameUsesExactPythonKeys(t *testing.T) {
	t.Parallel()
	for _, input := range []string{
		`{"Name":{"firstName":"Ignored"}}`,
		`{"name":{"firstname":"Ignored","LASTNAME":"Ignored"}}`,
		`{"name":{"firstName":"Old"},"name":{}}`,
	} {
		if name, ok := rules.AppleUserName(input); ok || name != "" {
			t.Errorf("AppleUserName(%s) = %q, %v, want no name", input, name, ok)
		}
	}
}
