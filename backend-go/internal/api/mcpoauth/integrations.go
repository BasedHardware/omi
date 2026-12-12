package mcpoauth

import (
	"context"
	"html"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const google = "google_calendar"

func googleKey(k string) bool {
	return slices.Contains([]string{google, "calendar", "gmail", "google_mail", "email", "contacts", "google_contacts"}, strings.ReplaceAll(strings.ToLower(strings.TrimSpace(k)), "-", "_"))
}
func source(k string) string {
	if k == "gmail" {
		return google
	}
	return k
}
func (p Ports) connect(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	d, bad := body(in)
	if bad != nil {
		return output{}, bad
	}
	key := in.Path("app_key")
	if googleKey(key) {
		return output{}, problem(409, "oauth_integration_requires_authorization_flow")
	}
	if _, ok := d["connected"]; !ok {
		d["connected"] = true
	}
	if _, ok := d["connected"].(bool); !ok {
		return output{}, apix.Invalid(apix.Issue{Type: "bool_parsing", Loc: []any{"body", "connected"}, Msg: "Input should be a valid boolean"})
	}
	for _, k := range []string{"access_token", "refresh_token"} {
		if _, ok := d[k].(string); !ok && d[k] != nil {
			return output{}, apix.Invalid(apix.Issue{Type: "string_type", Loc: []any{"body", k}, Msg: "Input should be a valid string"})
		}
	}
	delete(d, "granted_scopes")
	_, err := p.Store(ctx, c, c.Tenant()).Integration(key, d, false)
	return output{Body: object{"status": "ok", "app_key": key}}, err
}
func (p Ports) disconnect(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	old, err := p.Store(ctx, c, c.Tenant()).Integration(source(in.Path("app_key")), nil, true)
	if err != nil {
		return output{}, err
	}
	if old == nil {
		return output{}, problem(404, "Integration not found")
	}
	return output{Status: 204}, nil
}
func (p Ports) redirect() string {
	return strings.TrimRight(p.BaseURL, "/") + "/v2/integrations/google-calendar/callback"
}
func (p Ports) oauthURL(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	key := in.Path("app_key")
	if key == "gmail" {
		return output{}, problem(409, "integration_not_available")
	}
	if p.BaseURL == "" {
		return output{}, problem(500, "BASE_API_URL not configured")
	}
	if !googleKey(key) {
		return output{}, problem(400, "Unsupported integration: "+key)
	}
	state, _, err := p.Store(ctx, c, c.Tenant()).State(google, false)
	if err != nil {
		return output{}, problem(500, "Failed to initialize OAuth flow")
	}
	if p.GoogleClientID == "" {
		return output{}, problem(500, "Google Calendar not configured - GOOGLE_CLIENT_ID missing")
	}
	const prefix = "https://www.googleapis.com/auth/"
	scopes := prefix + "calendar " + prefix + "contacts.readonly " + prefix + "contacts.other.readonly"
	link := "https://accounts.google.com/o/oauth2/v2/auth?client_id=" + escape(p.GoogleClientID) + "&redirect_uri=" + escape(p.redirect()) + "&state=" + escape(state) + "&response_type=code&access_type=offline&prompt=consent&scope=" + escape(scopes)
	return output{Body: object{"auth_url": link}}, nil
}
func page(content string) output {
	return output{Raw: []byte("<!doctype html><html><body>" + content + "</body></html>"), Header: map[string]string{"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}}
}
func callbackPage(key, reason string) (output, error) {
	msg := map[string]string{"missing_code": "No authorization code received from Google Calendar.", "invalid_state": "Invalid or expired authentication request.", "config_error": "OAuth not properly configured.", "server_error": "An error occurred during authentication.", "": "Authentication Successful!"}
	q := "error=" + reason
	if reason == "" {
		q = "success=true"
	}
	link := "omi://" + escape(key) + "/callback?" + q
	return page("<p>" + msg[reason] + "</p><a href=\"" + html.EscapeString(link) + "\">Return to Omi</a>"), nil
}
func (p Ports) callback(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	key := in.Path("app_key")
	if !googleKey(key) {
		return callbackPage(key, "config_error")
	}
	if !p.GoogleConfigured || p.GoogleClientID == "" || p.BaseURL == "" {
		return callbackPage(google, "config_error")
	}
	code, state := last(in.Query("code")), last(in.Query("state"))
	if code == "" || state == "" {
		return callbackPage(google, "missing_code")
	}
	uid, verifier, err := p.Store(ctx, c, "").Consume(google, state, false)
	if err != nil || uid == "" {
		return callbackPage(google, "invalid_state")
	}
	tok, err := p.Provider.ExchangeCode(ctx, c, ProviderRequest{google, code, p.redirect(), verifier})
	if err != nil || tok.AccessToken == "" {
		return callbackPage(google, "server_error")
	}
	d := object{"connected": true, "access_token": tok.AccessToken, "granted_scopes": strings.Fields(tok.Scope)}
	if tok.RefreshToken != "" {
		d["refresh_token"] = tok.RefreshToken
	}
	if _, err = p.Store(ctx, c, uid).Integration(google, d, false); err != nil {
		return callbackPage(google, "server_error")
	}
	return callbackPage(google, "")
}
