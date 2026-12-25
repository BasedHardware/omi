package searchtools

import (
	"context"
	"crypto/sha256"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Push identifies a recipient and navigation payload.
type Push struct {
	UID           string `json:"uid"`
	Title         string `json:"title"`
	Body          string `json:"body"`
	Data          Object `json:"data"`
	AppID, Target string `json:"-"`
}

// App is the available integration manifest projection.
type App struct {
	Name, Target string
	Chat         bool
}

// Notifications resolves available apps, delivers pushes and appends chat messages.
type Notifications interface {
	Available(context.Context, apix.Call, string) (App, bool, error)
	Send(context.Context, apix.Call, Push) error
	Chat(context.Context, apix.Call, string, string) error
}

func (p Ports) direct(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	b := Push{Data: Object{}}
	if bad := decode(in, &b); bad != nil {
		return apix.Output{}, bad
	}
	if b.UID == "" {
		return apix.Output{}, reject(400, "uid is required")
	}
	if bad := decode(in, &b, "title", "body"); bad != nil {
		return apix.Output{}, bad
	}
	if c.Principal().Class != apix.AuthAdminKey {
		return apix.Output{}, reject(403, "You are not authorized to perform this action")
	}
	if err := p.Store.CheckTarget(ctx, c, b.UID); err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: Object{"status": "Ok"}}, p.Notifications.Send(ctx, c, b)
}

type message struct {
	UID     string `json:"uid"`
	App     string `json:"aid"`
	Message string `json:"message"`
}

func (p Ports) verify(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	var m message
	if bad := decode(in, &m); bad != nil {
		return apix.Principal{}, bad
	}
	if m.App == "" {
		return apix.Principal{}, reject(400, "aid (app id) in request body is required")
	}
	if m.Message == "" {
		return apix.Principal{}, reject(400, "message is required")
	}
	if m.UID == "" {
		return apix.Principal{}, reject(400, "uid is required")
	}
	token, ok := strings.CutPrefix(in.Header("Authorization"), "Bearer ")
	if !ok {
		return apix.Principal{}, reject(401, "Missing or invalid Authorization header. Must be 'Bearer API_KEY'")
	}
	token = strings.TrimPrefix(token, "sk_")
	if token == "" || p.AppKey == nil || !p.AppKey(m.App, sha256.Sum256([]byte(token))) {
		return apix.Principal{}, reject(403, "Invalid API key")
	}
	return apix.Principal{Tenant: m.UID, Scopes: []string{m.App}}, nil
}

func (p Ports) integration(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	var m message
	if bad := decode(in, &m); bad != nil {
		return apix.Output{}, bad
	}
	a := c.Principal()
	if a.Class != apix.AuthSignedToken || m.UID != c.Tenant() || len(a.Scopes) != 1 || a.Scopes[0] != m.App {
		return apix.Output{}, reject(403, "Invalid API key")
	}
	app, ok, err := p.Notifications.Available(ctx, c, m.App)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok {
		return apix.Output{}, reject(404, "App not found")
	}
	headers, err := p.Store.Reserve(ctx, c, m.App)
	if err != nil {
		return apix.Output{}, err
	}
	target, id, text := "app", m.App, m.Message
	if app.Chat && app.Target == "main" {
		target, id, text = "main", "", "["+app.Name+"]: "+text
	}
	push := Push{UID: m.UID, Title: app.Name, Body: m.Message, AppID: m.App, Target: target}
	if err = p.Notifications.Send(ctx, c, push); err != nil {
		return apix.Output{}, err
	}
	if app.Chat {
		err = p.Notifications.Chat(ctx, c, id, text)
	}
	return apix.Output{Header: headers, Body: Object{"status": "Ok"}}, err
}
