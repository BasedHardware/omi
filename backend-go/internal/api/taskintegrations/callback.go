package taskintegrations

import (
	"context"
	"html"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// CallbackExchange consumes the single-use state and saves the connection.
type CallbackExchange interface {
	Exchange(context.Context, apix.Call, string, string, string) (string, error)
}

// CallbackUnit binds OAuth returns to the tenant recorded at initiation.
func CallbackUnit(store CallbackExchange) apix.Unit {
	p := policy(apix.EffectMutation, apix.BodyNone)
	p.Auth = []apix.AuthClass{apix.AuthNone}
	p.Deletion = apix.GateNone
	p.Surface = apix.SurfaceOAuth
	u := apix.Unit{Name: "task-callback", Reasons: Reasons()}
	for _, key := range []string{"asana", "clickup", "google_tasks", "todoist"} {
		path := "/v2/integrations/" + strings.ReplaceAll(key, "_", "-") + "/callback"
		u.Routes = append(u.Routes, apix.Route{Method: "GET", Pattern: path, Policy: p, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			query := func(k string) string {
				v := in.Query(k)
				if len(v) == 0 {
					return ""
				}
				return v[len(v)-1]
			}
			outcome, err := store.Exchange(ctx, c, key, query("code"), query("state"))
			if err != nil {
				return apix.Output{}, mapError(err)
			}
			return apix.Output{Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}, Raw: callbackHTML(key, outcome)}, nil
		}})
	}
	return u
}

func callbackHTML(key, outcome string) []byte {
	name := map[string]string{"todoist": "Todoist", "asana": "Asana", "google_tasks": "Google Tasks", "clickup": "ClickUp"}[key]
	title, icon, message, description := name+" Auth", "✓", "Authentication Successful!", "Redirecting back to Omi..."
	target := "omi://" + key + "/callback?"
	spinner := "\n        <div class=\"spinner\"></div>\n        "
	if outcome == "" {
		target += "success=true"
		if key == "asana" || key == "clickup" {
			target += "&requires_setup=true"
		}
	} else {
		target += "error=" + outcome
		switch outcome {
		case "config_error":
			message, description = "Configuration Error", name+" OAuth not properly configured."
		case "invalid_state":
			message, description = "Security Error", "Invalid or expired authentication request."
		case "missing_code":
			message, description = "Authentication Error", "No authorization code received from "+name+"."
		}
		if message != "Authentication Successful!" {
			title += " Error"
			icon = "❌"
			spinner = ""
		}
	}
	return []byte(strings.NewReplacer("{{ title }}", title, "{{ icon }}", icon, "{{ message }}", message, "{{ description }}", description, "{{ redirect_url }}", html.EscapeString(target), "{{ spinner }}", spinner).Replace(callbackTemplate))
}

// Preserve the Python template whitespace for the HTML response.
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
