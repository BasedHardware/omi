package integrations

import (
	"context"
	_ "embed"
	"strings"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

//go:embed callback.html
var callbackHTML string

// GoogleCallback exchanges a code only after consuming a matching state.
type GoogleCallback interface {
	Redeem(context.Context, apix.Call, string, string) (bool, error)
}

// CallbackUnit returns an HTML deep link on both success and failure.
func CallbackUnit(provider GoogleCallback, configured bool) apix.Unit {
	p := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceOAuth, DataDomain: apix.DomainCredentials}
	handler := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		key := in.Path("app_key")
		if !googleProvider(key) {
			return callbackPage(key, "config_error"), nil
		}
		const google = "google_calendar"
		if !configured {
			return callbackPage(google, "config_error"), nil
		}
		last := func(name string) string {
			values := in.Query(name)
			if len(values) == 0 {
				return ""
			}
			return values[len(values)-1]
		}
		code, state := last("code"), last("state")
		if code == "" || state == "" {
			return callbackPage(google, "missing_code"), nil
		}
		valid, err := provider.Redeem(ctx, c, state, code)
		if !valid {
			return callbackPage(google, "invalid_state"), nil
		}
		reason := ""
		if err != nil {
			reason = "server_error"
		}
		return callbackPage(google, reason), nil
	}
	return apix.Unit{Name: "integration-callback", Reasons: []apix.Reason{ReadFailed}, Routes: []apix.Route{{Method: "GET", Pattern: "/v2/integrations/{app_key}/callback", Policy: p, Handle: handler}}}
}

func callbackPage(key, reason string) apix.Output {
	name := "Google Calendar"
	if key != "google_calendar" {
		next := true
		name = strings.Map(func(r rune) rune {
			initial := next
			next = !unicode.IsLetter(r)
			if initial {
				return unicode.ToTitle(r)
			}
			return unicode.ToLower(r)
		}, key)
	}
	title, icon, message, description := name+" Auth", "✓", "Authentication Successful!", "Redirecting back to Omi..."
	link := "omi://" + key + "/callback?"
	if reason == "" {
		link += "success=true"
	} else {
		title += " Error"
		link += "error=" + reason
		icon, message = "❌", "Authentication Error"
		switch reason {
		case "config_error":
			message, description = "Configuration Error", name+" OAuth not properly configured."
		case "invalid_state":
			message, description = "Security Error", "Invalid or expired authentication request."
		case "missing_code":
			description = "No authorization code received from " + name + "."
		default:
			description = "An error occurred during authentication."
		}
	}
	escape := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", "'", "&#39;", "\"", "&#34;").Replace
	spinner := ""
	if reason == "" {
		spinner = "\n        <div class=\"spinner\"></div>\n        "
	}
	page := strings.NewReplacer("{{ title }}", escape(title), "{{ icon }}", icon, "{{ message }}", message, "{{ description }}", escape(description), "{{ redirect_url }}", escape(link), "{{ spinner }}", spinner, "{{ space }}", " ").Replace(strings.TrimSuffix(callbackHTML, "\n"))
	return apix.Output{Raw: []byte(page), Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}}
}
