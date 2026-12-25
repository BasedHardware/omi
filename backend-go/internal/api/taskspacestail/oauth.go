package taskspacestail

import (
	"context"
	"errors"
	"html"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Grant authorizes persistence for the owner and provider bound to one state.
type Grant interface {
	Owner() string
	Persist(context.Context, apix.Call, Integration) error
}

// InvalidStateError reports an expired, mismatched or previously consumed state.
type InvalidStateError struct{}

func (InvalidStateError) Error() string { return "invalid oauth state" }

// OAuthState manages single-use OAuth authorization state.
type OAuthState interface {
	Issue(context.Context, apix.Call, string) (string, error)
	Consume(context.Context, apix.Call, string, string) (Grant, error)
}

func display(app string) string {
	switch app {
	case "todoist":
		return "Todoist"
	case "asana":
		return "Asana"
	case "google_tasks":
		return "Google Tasks"
	case "clickup":
		return "ClickUp"
	}
	return app
}

func callbackPath(app string) string {
	return "/v2/integrations/" + strings.ReplaceAll(app, "_", "-") + "/callback"
}

// quote follows urllib.parse.quote with its default safe slash.
func quote(s string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		v := s[i]
		if v >= 'a' && v <= 'z' || v >= 'A' && v <= 'Z' || v >= '0' && v <= '9' || strings.ContainsRune("-._~/", rune(v)) {
			b.WriteByte(v)
			continue
		}
		b.WriteByte('%')
		b.WriteByte(hex[v>>4])
		b.WriteByte(hex[v&15])
	}
	return b.String()
}

func (d Dependencies) authorize(ctx context.Context, c apix.Call, app string) (apix.Output, error) {
	if d.BaseURL == "" {
		return apix.Output{}, refuse(500, "BASE_API_URL not configured")
	}
	if display(app) == app {
		return apix.Output{}, refuse(400, "Unsupported integration: "+app)
	}
	id := quote(d.ClientIDs[app])
	if id == "" {
		return apix.Output{}, refuse(500, display(app)+" not configured")
	}
	state, err := d.State.Issue(ctx, c, app)
	if err != nil {
		return apix.Output{}, err
	}
	redirect := strings.TrimRight(d.BaseURL, "/") + callbackPath(app)
	params := "?client_id=" + id + "&redirect_uri=" + quote(redirect)
	var link string
	switch app {
	case "todoist":
		link = "https://todoist.com/oauth/authorize?client_id=" + id + "&scope=data:read_write&state=" + state + "&redirect_uri=" + redirect
	case "asana":
		link = "https://app.asana.com/-/oauth_authorize" + params + "&response_type=code&state=" + state + "&scope=" + quote("tasks:read tasks:write workspaces:read projects:read users:read")
	case "google_tasks":
		link = "https://accounts.google.com/o/oauth2/v2/auth" + params + "&response_type=code&scope=" + quote("https://www.googleapis.com/auth/tasks") + "&access_type=offline&prompt=consent&state=" + state
	case "clickup":
		link = "https://app.clickup.com/api" + params + "&state=" + state
	}
	return body(Document{"auth_url": link}), nil
}

type callback struct{ app, state, code string }

func (d Dependencies) callback(ctx context.Context, c apix.Call, r callback) (apix.Output, error) {
	p := d.Providers[r.app]
	if p == nil || d.ClientIDs[r.app] == "" || ((r.app == "google_tasks" || r.app == "asana") && d.BaseURL == "") {
		return r.page("config_error"), nil
	}
	if r.code == "" || r.state == "" {
		return r.page("missing_code"), nil
	}
	grant, err := d.State.Consume(ctx, c, r.app, r.state)
	if errors.Is(err, InvalidStateError{}) {
		return r.page("invalid_state"), nil
	}
	if err != nil {
		return r.failure("storage_failed")
	}
	v, err := p.Exchange(ctx, c, grant.Owner(), r.code, c.Operation("exchange_"+r.app+"_"+r.state))
	if err != nil {
		return r.failure("token_exchange_failed")
	}
	if v.Fields["access_token"] == "" {
		return r.page("no_access_token"), nil
	}
	v.Connected = true
	if r.app != "google_tasks" && r.app != "asana" {
		delete(v.Fields, "refresh_token")
		delete(v.Fields, "expires_at")
	}
	if err = grant.Persist(ctx, c, v); err != nil {
		return r.failure("storage_failed")
	}
	return r.page(""), nil
}

func (r callback) page(problem string) apix.Output {
	query := "success=true"
	title := "Authentication Successful!"
	message := "Redirecting back to Omi..."
	if problem != "" {
		query = "error=" + problem
		title = "Authentication Error"
		message = "An error occurred during authentication."
		switch problem {
		case "missing_code":
			message = "No authorization code received from " + display(r.app) + "."
		case "invalid_state":
			title = "Security Error"
			message = "Invalid or expired authentication request."
		case "config_error":
			title = "Configuration Error"
			message = display(r.app) + " OAuth not properly configured."
		}
	} else if r.app == "clickup" || r.app == "asana" {
		query += "&requires_setup=true"
	}
	link := "omi://" + r.app + "/callback?" + query
	page := `<!doctype html><meta charset="utf-8"><title>` + display(r.app) + ` Auth</title><h2>` + title + `</h2><p>` + message + `</p><a href="` + html.EscapeString(link) + `">Return to Omi</a><script>setTimeout(function(){window.location.href='` + link + `'},1000)</script>`
	return apix.Output{Raw: []byte(page), Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}}
}

// Provider failures are HTML redirects, including failed exchanges.
func (r callback) failure(code string) (apix.Output, error) { return r.page(code), nil }
