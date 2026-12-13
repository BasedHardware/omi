package rules_test

import (
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
)

// result is one Python outcome in testdata/vectors.json, which testdata/gen_vectors.py
// writes by running the helpers of backend/routers/auth.py.
type result struct {
	OK     bool   `json:"ok"`
	Detail string `json:"detail"`
}

type vectors struct {
	Redirect []struct {
		result
		In string `json:"in"`
	} `json:"redirect"`
	Challenge []struct {
		result
		Challenge *string `json:"challenge"`
		Method    *string `json:"method"`
	} `json:"challenge"`
	Verifier []struct {
		result
		Verifier *string `json:"verifier"`
	} `json:"verifier"`
	FlowID []struct {
		State  *string `json:"state"`
		FlowID string  `json:"flow_id"`
	} `json:"flow_id"`
	CallbackURL []struct {
		RedirectURI string  `json:"redirect_uri"`
		Code        string  `json:"code"`
		State       *string `json:"state"`
		URL         string  `json:"url"`
	} `json:"callback_url"`
	ProviderError []struct {
		In      string `json:"in"`
		Bounded string `json:"bounded"`
	} `json:"provider_error"`
	AppleUser []struct {
		In   *string `json:"in"`
		Name *string `json:"name"`
	} `json:"apple_user"`
	Authorize []struct {
		ClientID     string `json:"client_id"`
		Base         string `json:"base"`
		SID          string `json:"sid"`
		Google       string `json:"google"`
		GoogleSelect string `json:"google_select_account"`
		Apple        string `json:"apple"`
	} `json:"authorize"`
	JS []struct {
		In   string `json:"in"`
		JS   string `json:"js"`
		HTML string `json:"html"`
	} `json:"js"`
	Pages []struct {
		Code        string `json:"code"`
		State       string `json:"state"`
		RedirectURI string `json:"redirect_uri"`
		RedirectURL string `json:"redirect_url"`
		HTML        string `json:"html"`
	} `json:"pages"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile("testdata/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Redirect) < 60 || len(v.Pages) == 0 || len(v.JS) == 0 {
		t.Fatalf("vectors.json is truncated: %d redirects, %d pages", len(v.Redirect), len(v.Pages))
	}
	return v
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// everyScheme allows each custom scheme in the vectors, so the comparison with Python is
// about the grammar and not about the allow-list.
func everyScheme(t *testing.T) rules.Schemes {
	t.Helper()
	s, err := rules.NewSchemes([]string{
		"omi", "omi-computer", "omi-computer-dev", "com.omi.app", "omi-fix-rewind",
		"example-unlisted", "omi+x-y.z",
	})
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func TestRedirectNeverAcceptsWhatPythonRefuses(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).Redirect {
		got, refusal := rules.ParseRedirectURI(v.In, everyScheme(t))
		if refusal == nil && !v.OK {
			t.Errorf("%q: Go accepts, Python refuses (%s)", v.In, v.Detail)
		}
		if (refusal == nil) != got.Valid() {
			t.Errorf("%q: Valid() disagrees with the refusal", v.In)
		}
	}
}

func TestRedirectRefusalsCarryPythonsDetail(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).Redirect {
		_, refusal := rules.ParseRedirectURI(v.In, everyScheme(t))
		if refusal == nil || v.OK || refusal.Detail == "redirect_uri is malformed" {
			continue // accepted, or a departure with Go's own detail
		}
		if refusal.Detail != v.Detail {
			t.Errorf("%q: detail %q, Python %q", v.In, refusal.Detail, v.Detail)
		}
	}
}

func TestRedirectAcceptsEveryShapeTheClientsSend(t *testing.T) {
	t.Parallel()
	accepted := 0
	for _, v := range load(t).Redirect {
		strict := strings.ContainsAny(v.In, "@\\") || v.In != strings.TrimSpace(v.In)
		if !v.OK || strict {
			continue
		}
		if _, refusal := rules.ParseRedirectURI(v.In, everyScheme(t)); refusal == nil {
			accepted++
		}
	}
	// The vectors hold 24 well-formed URIs that both runtimes accept; a grammar that grew
	// stricter by accident would lower this.
	if accepted < 24 {
		t.Fatalf("Go accepts %d of the URIs Python accepts, want at least 24", accepted)
	}
}

func TestChallengeMatchesPython(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).Challenge {
		got, refusal := rules.ParseChallenge(deref(v.Challenge), deref(v.Method))
		switch {
		case (refusal == nil) != v.OK:
			t.Errorf("%q/%q: ok=%v, Python %v", deref(v.Challenge), deref(v.Method), refusal == nil, v.OK)
		case refusal != nil && refusal.Detail != v.Detail:
			t.Errorf("%q/%q: detail %q, Python %q", deref(v.Challenge), deref(v.Method), refusal.Detail, v.Detail)
		case refusal == nil && got.String() != deref(v.Challenge):
			t.Errorf("challenge changed: %q", got.String())
		}
	}
}

func TestVerifierSyntaxMatchesPython(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).Verifier {
		if !strings.HasPrefix(v.Detail, "code_verifier") {
			continue // accepted, or refused for its challenge or its hash
		}
		refusal := rules.CheckVerifier(deref(v.Verifier))
		if refusal == nil || refusal.Detail != v.Detail {
			t.Errorf("%q: refusal %v, Python %q", deref(v.Verifier), refusal, v.Detail)
		}
	}
}

func TestFlowIDMatchesPython(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).FlowID {
		if got := rules.FlowID(deref(v.State), v.State != nil); got != v.FlowID {
			t.Errorf("%q: %q, Python %q", deref(v.State), got, v.FlowID)
		}
	}
}

func TestCallbackURLMatchesPython(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).CallbackURL {
		redirect, refusal := rules.ParseRedirectURI(v.RedirectURI, everyScheme(t))
		if refusal != nil {
			t.Errorf("%q refused: %s", v.RedirectURI, refusal.Detail)
			continue
		}
		if got := rules.CallbackURL(redirect, v.Code, deref(v.State)); got != v.URL {
			t.Errorf("%q + %q: %q, Python %q", v.RedirectURI, deref(v.State), got, v.URL)
		}
	}
}

func TestDenialMatchesPythonsBoundedError(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).ProviderError {
		want := rules.DenialProvider
		switch v.Bounded {
		case "access_denied":
			want = rules.DenialCancelled
		case "provider_error_other":
			want = rules.DenialOther
		}
		if got := rules.ClassifyDenial(v.In); got != want {
			t.Errorf("%q: %d, want %d (%s)", v.In, got, want, v.Bounded)
		}
	}
}

func TestAppleUserNameMatchesPython(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).AppleUser {
		got, ok := rules.AppleUserName(deref(v.In))
		if ok != (v.Name != nil) || got != deref(v.Name) {
			t.Errorf("%q: %q %v, Python %v", deref(v.In), got, ok, v.Name)
		}
	}
}

func TestAuthorizeLocationMatchesPython(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).Authorize {
		target := rules.AuthorizeTarget{ClientID: v.ClientID, BaseURL: v.Base, SessionID: v.SID}
		if got := rules.AuthorizeLocation(rules.ProviderGoogle, target); got != v.Google {
			t.Errorf("google: %q, Python %q", got, v.Google)
		}
		if got := rules.AuthorizeLocation(rules.ProviderApple, target); got != v.Apple {
			t.Errorf("apple: %q, Python %q", got, v.Apple)
		}
		target.SelectAccount = true
		if got := rules.AuthorizeLocation(rules.ProviderGoogle, target); got != v.GoogleSelect {
			t.Errorf("google select_account: %q, Python %q", got, v.GoogleSelect)
		}
		if got := rules.AuthorizeLocation(rules.ProviderApple, target); got != v.Apple {
			t.Errorf("apple ignores select_account: %q", got)
		}
	}
}

func TestScriptAndHTMLEscapingMatchJinja(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).JS {
		if got := rules.JSString(v.In); got != v.JS {
			t.Errorf("JSString(%q) = %s, Jinja %s", v.In, got, v.JS)
		}
		if got := rules.HTMLEscape(v.In); got != v.HTML {
			t.Errorf("HTMLEscape(%q) = %s, markupsafe %s", v.In, got, v.HTML)
		}
	}
}

func TestCallbackPageMatchesJinjaByteForByte(t *testing.T) {
	t.Parallel()
	for _, v := range load(t).Pages {
		if got := rules.CallbackPage(v.Code, v.State, v.RedirectURL); got != v.HTML {
			t.Errorf("page for %q differs from Jinja's (%d bytes, want %d)", v.RedirectURI, len(got), len(v.HTML))
		}
	}
}

func TestPagesAreTheTemplatesPythonServes(t *testing.T) {
	t.Parallel()
	expired, err := os.ReadFile("../../../../../backend/templates/auth_link_expired.html")
	if err != nil {
		t.Fatal(err)
	}
	if got := rules.LinkExpiredPage(); got != strings.TrimSuffix(string(expired), "\n") {
		t.Error("auth_link_expired.html changed: run testdata/gen_vectors.py")
	}
	callback, err := os.ReadFile("../../../../../backend/templates/auth_callback.html")
	if err != nil {
		t.Fatal(err)
	}
	// With every expression replaced by its rendering of the empty string, the page is the
	// template with the five expressions swapped for those renderings.
	want := strings.TrimSuffix(string(callback), "\n")
	for _, expr := range []string{
		"{{ redirect_url | default('#') }}", "{{ code | tojson }}", "{{ state | tojson }}",
		"{{ (error if error is defined else '') | tojson }}", "{{ redirect_url | default('') | tojson }}",
	} {
		replacement := `""`
		if strings.Contains(expr, "'#'") {
			replacement = ""
		}
		want = strings.Replace(want, expr, replacement, 1)
	}
	if got := rules.CallbackPage("", "", ""); got != want {
		t.Error("auth_callback.html changed: run testdata/gen_vectors.py")
	}
}
