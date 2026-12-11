package authsession

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	formContentType    = "application/x-www-form-urlencoded"
	referralCookieName = "omi_desktop_referral"
	localDevDefaultUID = "local-dev-user"
)

func missing(where, name string) apix.Issue {
	return apix.Issue{Type: "missing", Loc: []any{where, name}, Msg: "Field required"}
}

func notBool(where, name, input string) apix.Issue {
	return apix.Issue{
		Type: "bool_parsing", Loc: []any{where, name},
		Msg: "Input should be a valid boolean, unable to interpret input", Input: input,
	}
}

// lastQuery is the last value of a query parameter, as Starlette's multidict returns it.
func lastQuery(in apix.Input, name string) (string, bool) {
	values := in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

// form decodes a urlencoded body. Any other content type is a form with no fields, which is
// what FastAPI sees, so every required field is then reported missing.
func form(in apix.Input) rules.Form {
	media, _, _ := strings.Cut(in.Header("content-type"), ";")
	if strings.ToLower(strings.TrimSpace(media)) != formContentType {
		return rules.Form{}
	}
	return rules.ParseForm(string(in.Body))
}

type authorizeRequest struct {
	provider      string
	redirectURI   string
	state         string
	stated        bool
	challenge     string
	method        string
	selectAccount bool
	acceptsHTML   bool
	cookie        string
}

func decodeAuthorize(in apix.Input) (authorizeRequest, *apix.Error) {
	var req authorizeRequest
	var problems []apix.Issue
	var ok bool
	if req.provider, ok = lastQuery(in, "provider"); !ok {
		problems = append(problems, missing("query", "provider"))
	}
	if req.redirectURI, ok = lastQuery(in, "redirect_uri"); !ok {
		problems = append(problems, missing("query", "redirect_uri"))
	}
	if raw, sent := lastQuery(in, "select_account"); sent {
		if req.selectAccount, ok = rules.ParseBool(raw); !ok {
			problems = append(problems, notBool("query", "select_account", raw))
		}
	}
	if len(problems) > 0 {
		return authorizeRequest{}, apix.Invalid(problems...)
	}
	req.state, req.stated = lastQuery(in, "state")
	req.challenge, _ = lastQuery(in, "code_challenge")
	req.method, _ = lastQuery(in, "code_challenge_method")
	req.acceptsHTML = rules.AcceptsHTML(in.Header("accept"))
	req.cookie, _ = rules.CookieValue(in.Header("cookie"), referralCookieName)
	return req, nil
}

type callbackRequest struct {
	provider rules.Provider
	code     string
	state    string
	denial   string
	userJSON string
}

func decodeGoogleCallback(in apix.Input) (callbackRequest, *apix.Error) {
	req := callbackRequest{provider: rules.ProviderGoogle}
	req.code, _ = lastQuery(in, "code")
	req.state, _ = lastQuery(in, "state")
	req.denial, _ = lastQuery(in, "error")
	return req, nil
}

func decodeAppleCallback(in apix.Input) (callbackRequest, *apix.Error) {
	req := callbackRequest{provider: rules.ProviderApple}
	f := form(in)
	var problems []apix.Issue
	var ok bool
	if req.code, ok = f.Last("code"); !ok {
		problems = append(problems, missing("body", "code"))
	}
	if req.state, ok = f.Last("state"); !ok {
		problems = append(problems, missing("body", "state"))
	}
	if len(problems) > 0 {
		return callbackRequest{}, apix.Invalid(problems...)
	}
	req.denial, _ = f.Last("error")
	req.userJSON, _ = f.Last("user")
	return req, nil
}

type tokenRequest struct {
	grantType   string
	code        string
	redirectURI string
	verifier    string
	customToken bool
}

func decodeToken(in apix.Input) (tokenRequest, *apix.Error) {
	var req tokenRequest
	f := form(in)
	var problems []apix.Issue
	var ok bool
	if req.grantType, ok = f.Last("grant_type"); !ok {
		problems = append(problems, missing("body", "grant_type"))
	}
	if req.code, ok = f.Last("code"); !ok {
		problems = append(problems, missing("body", "code"))
	}
	if req.redirectURI, ok = f.Last("redirect_uri"); !ok {
		problems = append(problems, missing("body", "redirect_uri"))
	}
	if raw, sent := f.Last("use_custom_token"); sent {
		if req.customToken, ok = rules.ParseBool(raw); !ok {
			problems = append(problems, notBool("body", "use_custom_token", raw))
		}
	}
	if len(problems) > 0 {
		return tokenRequest{}, apix.Invalid(problems...)
	}
	req.verifier, _ = f.Last("code_verifier")
	return req, nil
}

type localDevRequest struct {
	uid   string
	email string
}

func decodeLocalDev(in apix.Input) (localDevRequest, *apix.Error) {
	f := form(in)
	req := localDevRequest{uid: localDevDefaultUID}
	if uid, ok := f.Last("uid"); ok {
		req.uid = uid
	}
	req.email, _ = f.Last("email")
	return req, nil
}

// tokenWire is the token route's body (routers/auth.py:745-752, 771).
type tokenWire struct {
	Provider    string  `json:"provider"`
	IDToken     string  `json:"id_token"`
	AccessToken *string `json:"access_token"`
	ProviderID  string  `json:"provider_id"`
	TokenType   string  `json:"token_type"`
	ExpiresIn   int     `json:"expires_in"`
	CustomToken *string `json:"custom_token,omitempty"`
}

// localDevWire is the local-development route's body (routers/auth.py:1344).
type localDevWire struct {
	CustomToken string `json:"custom_token"`
	UID         string `json:"uid"`
	Provider    string `json:"provider"`
}

// redirect is authorize's answer: a 307 to the provider, or the expired-link page.
type redirect struct {
	location string
	page     string
}

// htmlBody is a page sent as it is. Output.Body is JSON, so the bytes go out as a stream
// of one write (docs/ports/authsession/requests/apix-raw-body.md asks for a plain field).
type htmlBody string

// write is the Output.Stream of a page.
func (h htmlBody) write(_ context.Context, w apix.StreamWriter) error {
	if _, err := w.Write([]byte(h)); err != nil {
		return err
	}
	return w.Flush()
}

func encodeRedirect(r redirect) apix.Output {
	if r.page != "" {
		return apix.Output{Status: 400, Stream: htmlBody(r.page).write, Header: map[string]string{
			"Content-Type":            "text/html; charset=utf-8",
			"Cache-Control":           "no-store",
			"Referrer-Policy":         "no-referrer",
			"X-Content-Type-Options":  "nosniff",
			"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
			"Vary":                    "Accept",
		}}
	}
	return apix.Output{Status: 307, Header: map[string]string{"Location": r.location}}
}

// page is a callback's answer: the HTML that hands the one-time code to the client.
type page struct{ html string }

func encodePage(p page) apix.Output {
	return apix.Output{Status: 200, Stream: htmlBody(p.html).write, Header: map[string]string{
		"Content-Type":    "text/html; charset=utf-8",
		"Cache-Control":   "no-store",
		"Referrer-Policy": "no-referrer",
	}}
}

func encodeToken(t tokenWire) apix.Output {
	return apix.Output{Status: 200, Body: t, Header: map[string]string{
		"Cache-Control": "no-store",
		"Pragma":        "no-cache",
	}}
}

func encodeLocalDev(w localDevWire) apix.Output {
	return apix.Output{Status: 200, Body: w, Header: map[string]string{"Cache-Control": "no-store"}}
}
