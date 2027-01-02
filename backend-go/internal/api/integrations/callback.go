package integrations

import (
	"context"
	"strings"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// GoogleCallback exchanges a code only after consuming a matching state.
type GoogleCallback interface {
	Redeem(context.Context, apix.Call, string, string) (bool, error)
}

func callbackPolicy() apix.Policy {
	return apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceOAuth, DataDomain: apix.DomainCredentials}
}

func callbackFailure() (apix.Output, error) {
	return apix.Output{}, &apix.Error{Status: 500, Reason: ReadFailed, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func lastParam(in apix.Input, name string) string {
	values := in.Query(name)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

// CallbackExchange consumes the single-use state and saves the connection.
type CallbackExchange interface {
	Exchange(context.Context, apix.Call, string, string, string) (string, error)
}

// TaskCallbackUnit binds OAuth returns to the tenant recorded at initiation.
func TaskCallbackUnit(store CallbackExchange) apix.Unit {
	p := callbackPolicy()
	u := apix.Unit{Name: "task-callback", Reasons: []apix.Reason{ReadFailed}}
	for _, key := range []string{"asana", "clickup", "google_tasks", "todoist"} {
		path := "/v2/integrations/" + strings.ReplaceAll(key, "_", "-") + "/callback"
		u.Routes = append(u.Routes, apix.Route{Method: "GET", Pattern: path, Policy: p, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			outcome, err := store.Exchange(ctx, c, key, lastParam(in, "code"), lastParam(in, "state"))
			if err != nil || outcome == "malformed_state" {
				return callbackFailure()
			}
			return callbackPage(key, outcome, true), nil
		}})
	}
	return u
}

// CallbackUnit returns an HTML deep link on both success and failure.
func CallbackUnit(provider GoogleCallback, configured bool) apix.Unit {
	p := callbackPolicy()
	handler := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		key := in.Path("app_key")
		if !googleProvider(key) {
			return callbackPage(key, "config_error", false), nil
		}
		const google = "google_calendar"
		if !configured {
			return callbackPage(google, "config_error", false), nil
		}
		code, state := lastParam(in, "code"), lastParam(in, "state")
		if code == "" || state == "" {
			return callbackPage(google, "missing_code", false), nil
		}
		valid, err := provider.Redeem(ctx, c, state, code)
		if !valid && err != nil {
			return callbackFailure()
		}
		if !valid {
			return callbackPage(google, "invalid_state", false), nil
		}
		reason := ""
		if err != nil {
			reason = "server_error"
		}
		return callbackPage(google, reason, false), nil
	}
	return apix.Unit{Name: "integration-callback", Reasons: []apix.Reason{ReadFailed}, Routes: []apix.Route{{Method: "GET", Pattern: "/v2/integrations/{app_key}/callback", Policy: p, Handle: handler}}}
}

func callbackPage(key, reason string, task bool) apix.Output {
	name := "Google Calendar"
	if task {
		name = map[string]string{"todoist": "Todoist", "asana": "Asana", "google_tasks": "Google Tasks", "clickup": "ClickUp"}[key]
	} else if key != "google_calendar" {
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
		if task && (key == "asana" || key == "clickup") {
			link += "&requires_setup=true"
		}
	} else {
		link += "error=" + reason
	}
	// Task exchange and storage failures still use the success template.
	success := reason == "" || task && reason != "config_error" && reason != "missing_code" && reason != "invalid_state"
	if !success {
		title += " Error"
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
	if success {
		spinner = "\n        <div class=\"spinner\"></div>\n        "
	}
	page := strings.NewReplacer("{{ title }}", escape(title), "{{ icon }}", icon, "{{ message }}", message, "{{ description }}", escape(description), "{{ redirect_url }}", escape(link), "{{ spinner }}", spinner).Replace(callbackTemplate)
	return apix.Output{Raw: []byte(page), Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}}
}

const callbackTemplate = `<!DOCTYPE html>
<html>
<head>
    <title>{{ title }} - Omi</title>
    <meta charset="UTF-8">
    <meta http-equiv="refresh" content="1;url={{ redirect_url }}">
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100vh;
            margin: 0;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
        }
        .container {
            text-align: center;
            padding: 2rem;
            background: rgba(255, 255, 255, 0.1);
            border-radius: 20px;
            backdrop-filter: blur(10px);
            max-width: 500px;
        }
        h2 {` + " " + `
            margin: 0 0 1rem 0;` + " " + `
            font-size: 1.5rem;
        }
        .spinner {
            border: 3px solid rgba(255, 255, 255, 0.3);
            border-radius: 50%;
            border-top: 3px solid white;
            width: 40px;
            height: 40px;
            animation: spin 1s linear infinite;
            margin: 20px auto;
        }
        @keyframes spin {
            0% { transform: rotate(0deg); }
            100% { transform: rotate(360deg); }
        }
        p {
            margin: 0.5rem 0;
            line-height: 1.5;
        }
        .small-text {
            font-size: 0.9em;
            margin-top: 20px;
        }
        a {
            color: white;
            text-decoration: underline;
        }
        a:hover {
            opacity: 0.8;
        }
    </style>
</head>
<body>
    <div class="container">
        <h2>{{ icon }} {{ message }}</h2>
        {{ spinner }}
        <p>{{ description }}</p>
        <p class="small-text">
            If you're not redirected automatically,` + " " + `
            <a href="{{ redirect_url }}">click here</a>
        </p>
    </div>
    <script>
        setTimeout(function() {
            window.location.href = '{{ redirect_url }}';
        }, 1000);
    </script>
</body>
</html>`
