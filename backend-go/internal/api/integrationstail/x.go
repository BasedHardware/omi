package integrationstail

import (
	"context"
	"encoding/json"
	"errors"
	"html"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// State owns single-use PKCE state and owner-fenced X connections.
type State interface {
	Authorize(context.Context, apix.Call, *string) (string, error)
	Consume(context.Context, apix.Call, string) (Grant, error)
	Connect(context.Context, apix.Call, Grant, Tokens, time.Time) error
	Disconnect(context.Context, apix.Call, time.Time) error
}

// Grant is recovered only from an atomic state consumption.
type Grant struct{ Owner, Verifier, Redirect string }

// Tokens includes optional best-effort account lookup fields.
type Tokens struct {
	Access, Refresh, Scope, Handle, UserID string
	Lifetime                               time.Duration
}

// X exchanges a code and admits sync work. Initial must return after admission.
type X interface {
	Exchange(context.Context, apix.Call, string, string) (Tokens, error)
	Initial(context.Context, apix.Call, string) error
	Sync(context.Context, apix.Call) (Sync, error)
}

// Sync reports provider results without executing extraction in the request.
type Sync struct {
	Success  bool    `json:"success"`
	Source   *string `json:"source"`
	Posts    int     `json:"new_posts"`
	Memories int     `json:"memories_created"`
	Error    *string `json:"error"`
}

// Authorization failures retain the Python 200 response envelope.
var (
	ErrDisabled = errors.New("x_oauth_not_configured")
	ErrRedirect = errors.New("invalid_redirect_url")
)

func redirect(in apix.Input) ([]string, *apix.Error) { return in.Query("success_redirect_url"), nil }
func (p Ports) authorize(ctx context.Context, c apix.Call, values []string) (result, error) {
	var dest *string
	if len(values) > 0 {
		dest = &values[len(values)-1]
	}
	link, err := p.State.Authorize(ctx, c, dest)
	if err == nil {
		return result{"success": true, "auth_url": link, "error": nil}, nil
	}
	reason := "internal_error"
	for _, e := range []error{ErrDisabled, ErrRedirect} {
		if errors.Is(err, e) {
			reason = e.Error()
		}
	}
	return result{"success": false, "auth_url": nil, "error": reason}, nil
}

type callback struct{ code, state, problem string }

func callbackQuery(in apix.Input) (callback, *apix.Error) {
	return callback{query(in, "code", ""), query(in, "state", ""), query(in, "error", "")}, nil
}

type page struct{ target, message string }

func render(v page) apix.Output {
	js, err := json.Marshal(v.target)
	if err != nil {
		return apix.Output{Status: 500}
	}
	raw := `<!doctype html><html><head><meta charset="utf-8"><title>X · Omi</title><meta http-equiv="refresh" content="0;url=` + html.EscapeString(v.target) + `"></head><body><h2>` + html.EscapeString(v.message) + `</h2><p>Returning to Omi…</p><script>setTimeout(function(){window.location.href=` + string(js) + `;},150);</script></body></html>`
	return apix.Output{Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}, Raw: []byte(raw)}
}
func (p Ports) callback(ctx context.Context, c apix.Call, r callback) (page, error) {
	return p.callbackPage(ctx, c, r), nil
}
func (p Ports) callbackPage(ctx context.Context, c apix.Call, r callback) page {
	const fallback = "omi://x/callback"
	if r.problem != "" {
		return page{fallback + "?error=access_denied", "Connection cancelled"}
	}
	if r.code == "" || r.state == "" {
		return page{fallback + "?error=missing_code", "Connection cancelled"}
	}
	g, err := p.State.Consume(ctx, c, r.state)
	if err != nil || g.Owner == "" {
		return page{fallback + "?error=invalid_state", "Link expired"}
	}
	if g.Redirect == "" {
		g.Redirect = fallback
	}
	tokens, err := p.X.Exchange(ctx, c, r.code, g.Verifier)
	if err == nil {
		err = p.State.Connect(ctx, c, g, tokens, p.Clock.Now().UTC())
	}
	if err == nil {
		err = p.X.Initial(ctx, c, g.Owner)
	}
	if err != nil {
		return page{g.Redirect + "?error=exchange_failed", "Connection failed"}
	}
	return page{g.Redirect + "?status=success", "X connected"}
}
func (p Ports) disconnect(ctx context.Context, c apix.Call) (result, error) {
	return result{"success": true}, p.State.Disconnect(ctx, c, p.Clock.Now().UTC())
}

// XAccount binds the two operations that need no provider calls.
func XAccount(state State, c clock.Clock) apix.Unit {
	p := Ports{State: state, Clock: c}
	routes := []apix.Route{p.oauthURLRoute(), p.disconnectRoute()}
	for i := range routes {
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "x-account", Reasons: Reasons(), Routes: routes}
}

func (p Ports) xRoutes() []apix.Route {
	cb := route("GET", "/v1/x/oauth/callback", apix.BodyNone, apix.Typed(callbackQuery, p.callback, render))
	cb.Policy.Auth = []apix.AuthClass{apix.AuthNone}
	cb.Policy.Deletion = apix.GateNone
	cb.Policy.Surface = apix.SurfaceOAuth
	return []apix.Route{
		p.oauthURLRoute(), cb,
		route("POST", "/v1/x/sync", apix.BodyNone, apix.NoInputJSON(func(ctx context.Context, c apix.Call) (Sync, error) { return p.X.Sync(ctx, c) })),
		p.disconnectRoute(),
	}
}

func (p Ports) oauthURLRoute() apix.Route {
	return route("GET", "/v1/x/oauth-url", apix.BodyNone, apix.Typed(redirect, p.authorize, body[result]))
}

func (p Ports) disconnectRoute() apix.Route {
	return route("POST", "/v1/x/disconnect", apix.BodyNone, apix.NoInputJSON(p.disconnect))
}
