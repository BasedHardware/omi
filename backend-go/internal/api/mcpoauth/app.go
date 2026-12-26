package mcpoauth

import (
	"bytes"
	"context"
	"crypto/hmac"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AppTokenUnit completes the marketplace consent flow.
func AppTokenUnit(accounts Accounts, webhooks OutboundWebhookSender) apix.Unit {
	p := Ports{Accounts: accounts, Webhooks: webhooks}
	var r routes
	r.add("POST", "/v1/oauth/token", []apix.AuthClass{apix.AuthSignedToken}, apix.SurfaceOAuth, apix.DomainAuth, write, p.appToken)
	return apix.Unit{Name: "app-token", Reasons: Reasons(), Routes: r}
}

func consentFields(in apix.Input) (map[string]string, *apix.Error) {
	kind, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil {
		kind = ""
	}
	switch kind {
	case "application/x-www-form-urlencoded":
		return form(string(in.Body)), nil
	case "multipart/form-data":
		if params["boundary"] == "" {
			return nil, problem(400, "Missing boundary in multipart.")
		}
		return multipartConsent(in.Body, params["boundary"])
	}
	return map[string]string{}, nil
}

func multipartConsent(body []byte, boundary string) (map[string]string, *apix.Error) {
	data := map[string]string{}
	reader := multipart.NewReader(bytes.NewReader(body), boundary)
	for count := 0; ; count++ {
		item, err := reader.NextRawPart()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return nil, problem(400, "There was an error parsing the body")
		}
		if count >= 1000 {
			return nil, problem(400, "Too many fields. Maximum number of fields is 1000.")
		}
		value, err := io.ReadAll(item)
		if err != nil {
			return nil, problem(400, "There was an error parsing the body")
		}
		if item.FileName() == "" {
			data[item.FormName()] = string(value)
		}
	}
	return data, nil
}

// Only the signed verifier sees cookies. A CSRF match is no proof of identity.
func verifyCSRF(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	f, invalid := consentFields(in)
	if invalid != nil {
		return apix.Principal{}, invalid
	}
	var issues []apix.Issue
	for _, k := range []string{"firebase_id_token", "app_id", "csrf_token"} {
		if f[k] == "" {
			issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", k}, Msg: "Field required"})
		}
	}
	if len(issues) > 0 {
		return apix.Principal{}, apix.Invalid(issues...)
	}
	cookie := ""
	for part := range strings.SplitSeq(in.Header("Cookie"), ";") {
		k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
		if k == "omi_oauth_csrf" {
			cookie = strings.Trim(v, "\"")
		}
	}
	if cookie == "" || !hmac.Equal([]byte(cookie), []byte(f["csrf_token"])) {
		return apix.Principal{}, problem(403, "This authorization request is invalid or expired. Please restart the connection from the app.")
	}
	return apix.Principal{Class: apix.AuthSignedToken}, nil
}
func (p Ports) appToken(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	f, invalid := consentFields(in)
	if invalid != nil {
		return output{}, invalid
	}
	uid, err := p.Accounts.VerifyFirebase(ctx, c, f["firebase_id_token"])
	if refusal, ok := errors.AsType[*apix.Error](err); ok {
		return output{}, refusal
	}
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
		if err := p.enableConsent(ctx, c, uid, f["app_id"], app); err != nil {
			return output{}, err
		}
	}
	var state any
	if f["state"] != "" {
		state = f["state"]
	}
	return output{Body: object{"uid": uid, "redirect_url": app.Home, "state": state}}, nil
}

func (p Ports) enableConsent(ctx context.Context, c apix.Call, uid, id string, app App) error {
	if app.PrivateDenied {
		return problem(403, "This app is private and you are not authorized to enable it.")
	}
	if bad := p.setup(ctx, c, app, uid); bad != nil {
		return bad
	}
	if app.PaidAppID != "" {
		paid, readErr := p.Accounts.HasPaid(ctx, c, uid, app.PaidAppID)
		if readErr != nil {
			return readErr
		}
		if !paid {
			return problem(403, "This is a paid app. Please purchase the app before authorizing.")
		}
	}
	if err := p.Accounts.Enable(ctx, c, uid, id, app); err != nil {
		return problem(500, "Could not automatically enable the app. Please try again or enable it manually.")
	}
	return nil
}

func (p Ports) setup(ctx context.Context, c apix.Call, app App, uid string) *apix.Error {
	if app.SetupURL != "" {
		if !p.Webhooks.PublicTarget(ctx, c, app.SetupURL) {
			return problem(400, "This app is misconfigured (setup URL is not a public address). Please contact the app developer.")
		}
		complete, e := p.Webhooks.SetupComplete(ctx, c, app.SetupURL, uid)
		if refusal, ok := errors.AsType[*apix.Error](e); ok {
			return refusal
		}
		if e != nil {
			return problem(503, "Failed to verify app setup completion. Please try again later or contact support.")
		}
		if !complete {
			return problem(400, "App setup is not completed. Please complete app setup before authorizing.")
		}
	}
	return nil
}
