package telemetry

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"html"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// unsubscribePurpose is LIFECYCLE_PURPOSE: what the signature binds a uid to.
const unsubscribePurpose = "lifecycle"

// The three pages of the unsubscribe routes (backend/routers/email_preferences.py:54-84).
const (
	unsubscribeErrorPage = "<html><body><h1>This unsubscribe link is invalid or has expired.</h1>" +
		"<p>If you followed a link from an email, please make sure you copied the whole address.</p>" +
		"</body></html>"
	unsubscribeDonePage = "<html><body><h1>You have been unsubscribed.</h1>" +
		"<p>You will no longer receive this kind of email from Omi.</p>" +
		"</body></html>"
	htmlContentType = "text/html; charset=utf-8"
)

// MintUnsubscribeToken is mint_unsubscribe_token: base64url(uid) "." base64url(HMAC-SHA256
// (key, uid ":lifecycle")), both unpadded. The token never expires, by design: a link in an
// old email must keep working (backend/utils/email/lifecycle.py:23-26).
func MintUnsubscribeToken(key []byte, uid string) string {
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(uid + ":" + unsubscribePurpose))
	return base64.RawURLEncoding.EncodeToString([]byte(uid)) + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

// verifyUnsubscribeToken is verify_unsubscribe_token: the uid a token authorizes. The uid
// half only names whose token to mint; the whole token is then compared in constant time
// with the freshly minted one, so neither half is checked on its own. An empty key refuses
// every token.
func verifyUnsubscribeToken(key []byte, token string) (string, bool) {
	if len(key) == 0 {
		return "", false
	}
	encoded, _, found := strings.Cut(token, ".")
	if !found {
		return "", false
	}
	raw, err := base64.RawURLEncoding.DecodeString(encoded)
	if err != nil || len(raw) == 0 || !utf8.Valid(raw) {
		return "", false
	}
	uid := string(raw)
	if !hmac.Equal([]byte(token), []byte(MintUnsubscribeToken(key, uid))) {
		return "", false
	}
	return uid, true
}

// unsubscribeRefused is the one neutral answer to every failure of either route: it does
// not say whether the token was wrong or the write failed.
func unsubscribeRefused(reason apix.Reason) *apix.Error {
	return &apix.Error{
		Status: 400, Reason: reason, Raw: []byte(unsubscribeErrorPage),
		Header: map[string]string{"Content-Type": htmlContentType},
	}
}

func htmlPage(page string) apix.Output {
	return apix.Output{Status: 200, Raw: []byte(page), Reason: ReasonUnsubscribeServed, Header: map[string]string{"Content-Type": htmlContentType}}
}

func queryToken(in apix.Input) string {
	values := in.Query("token")
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

// decodeUnsubscribe verifies the token of the confirm-page route, which has no principal.
func (u *unit) decodeUnsubscribe(in apix.Input) (string, *apix.Error) {
	token := queryToken(in)
	if _, ok := verifyUnsubscribeToken(u.key, token); !ok {
		return "", unsubscribeRefused(ReasonUnsubscribeInvalid)
	}
	return token, nil
}

// confirmPage is the one-button form that posts the token back. It is served only to a
// caller who already holds the token.
func confirmPage(token string) apix.Output {
	return htmlPage("<html><body><h1>Unsubscribe from Omi emails?</h1>" +
		"<p>You will stop receiving onboarding and re-engagement email. " +
		"This does not affect email you ask for, or your account.</p>" +
		`<form method="post" action="/email/unsubscribe?token=` + html.EscapeString(token) + `">` +
		`<button type="submit">Unsubscribe</button>` +
		"</form>" +
		"</body></html>")
}

// verifyUnsubscribe is the writer route's signed-token verifier: the token names its owner.
func (u *unit) verifyUnsubscribe(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	uid, ok := verifyUnsubscribeToken(u.key, queryToken(in))
	if !ok {
		return apix.Principal{}, unsubscribeRefused(ReasonUnsubscribeInvalid)
	}
	return apix.Principal{Class: apix.AuthSignedToken, Tenant: uid}, nil
}
