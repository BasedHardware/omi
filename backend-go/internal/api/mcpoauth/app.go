package mcpoauth

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"encoding/base64"
	"html"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) appAuthorize(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	id := last(in.Query("app_id"))
	if id == "" {
		return output{}, missing("query", "app_id")
	}
	app, ok, err := p.Accounts.App(ctx, c, "", id)
	if err != nil {
		return output{}, err
	}
	if !ok {
		return output{}, problem(404, "App not found")
	}
	if !app.External {
		return output{}, problem(400, "App does not support external integration")
	}
	if app.Home == "" {
		return output{}, problem(400, "App home URL not configured for this app.")
	}
	var data [32]byte
	rand.Read(data[:])
	token := base64.RawURLEncoding.EncodeToString(data[:])
	o := page("<h1>" + html.EscapeString(app.Name) + "</h1><form method=\"post\" action=\"/v1/oauth/token\">" +
		hidden("app_id", id) + hidden("state", last(in.Query("state"))) + hidden("csrf_token", token) + "</form>")
	o.Header["Set-Cookie"] = "omi_oauth_csrf=" + token + "; HttpOnly; Max-Age=600; Path=/; SameSite=strict; Secure"
	return o, nil
}
func hidden(name, v string) string {
	return "<input type=\"hidden\" name=\"" + name + "\" value=\"" + html.EscapeString(v) + "\">"
}

// Only the signed verifier sees cookies. A CSRF match is no proof of identity.
func verifyCSRF(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	f := form(string(in.Body))
	for _, k := range []string{"firebase_id_token", "app_id", "csrf_token"} {
		if f[k] == "" {
			return apix.Principal{}, missing("body", k)
		}
	}
	cookie := ""
	for part := range strings.SplitSeq(in.Header("Cookie"), ";") {
		k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
		if k == "omi_oauth_csrf" {
			cookie = v
		}
	}
	if cookie == "" || !hmac.Equal([]byte(cookie), []byte(f["csrf_token"])) {
		return apix.Principal{}, problem(403, "This authorization request is invalid or expired. Please restart the connection from the app.")
	}
	return apix.Principal{Class: apix.AuthSignedToken}, nil
}
func (p Ports) appToken(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	f := form(string(in.Body))
	uid, err := p.Accounts.VerifyFirebase(ctx, c, f["firebase_id_token"])
	if err != nil || uid == "" {
		return output{}, problem(401, "Invalid Firebase ID token.")
	}
	app, ok, err := p.Accounts.App(ctx, c, uid, f["app_id"])
	if err != nil {
		return output{}, err
	}
	if !ok {
		return output{}, problem(404, "App not found")
	}
	if !app.External || app.Home == "" {
		return output{}, problem(400, "App not configured for OAuth or app home URL not set")
	}
	if !app.Enabled {
		if app.PrivateDenied {
			return output{}, problem(403, "This app is private and you are not authorized to enable it.")
		}
		if bad := p.setup(ctx, c, app, uid); bad != nil {
			return output{}, bad
		}
		if app.PaymentRequired {
			return output{}, problem(403, "This is a paid app. Please purchase the app before authorizing.")
		}
		if err = p.Accounts.Enable(ctx, c, uid, f["app_id"]); err != nil {
			return output{}, problem(500, "Could not automatically enable the app. Please try again or enable it manually.")
		}
	}
	var state any
	if f["state"] != "" {
		state = f["state"]
	}
	return output{Body: object{"uid": uid, "redirect_url": app.Home, "state": state}}, nil
}

func (p Ports) setup(ctx context.Context, c apix.Call, app App, uid string) *apix.Error {
	if app.SetupURL != "" {
		if !p.Webhooks.PublicTarget(ctx, c, app.SetupURL) {
			return problem(400, "This app is misconfigured (setup URL is not a public address). Please contact the app developer.")
		}
		complete, e := p.Webhooks.SetupComplete(ctx, c, app.SetupURL, uid)
		if e != nil {
			return problem(503, "Failed to verify app setup completion. Please try again later or contact support.")
		}
		if !complete {
			return problem(400, "App setup is not completed. Please complete app setup before authorizing.")
		}
	}
	return nil
}
