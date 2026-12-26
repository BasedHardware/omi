package taskintegrations

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// OAuthStates binds one callback to the initiating tenant and integration.
type OAuthStates interface {
	Issue(context.Context, apix.Call, string, string, string, time.Time) (string, error)
}

// OAuthUnit starts a connection. The callback still consumes the state in Python.
func OAuthUnit(states OAuthStates, clk clock.Clock, env func(string) string) apix.Unit {
	base := env("BASE_API_URL")
	names := map[string]string{"todoist": "Todoist", "asana": "Asana", "google_tasks": "Google Tasks", "clickup": "ClickUp"}
	clients := map[string]string{}
	for key := range names {
		clients[key] = env(strings.ToUpper(key) + "_CLIENT_ID")
	}
	p := policy(apix.EffectMutation, apix.BodyNone)
	p.AuthActivity = apix.AuthWithActivityHooks
	route := apix.Route{Method: "GET", Pattern: "/v1/task-integrations/{app_key}/oauth-url", Policy: p, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if base == "" {
			return apix.Output{}, refuse(500, reasonStore, "BASE_API_URL not configured")
		}
		key := in.Path("app_key")
		name, known := names[key]
		if !known {
			return apix.Output{}, refuse(400, reasonInvalid, "Unsupported integration: "+key)
		}
		if clients[key] == "" {
			return apix.Output{}, refuse(500, reasonStore, name+" not configured")
		}
		redirect := strings.TrimRight(base, "/") + "/v2/integrations/" + strings.ReplaceAll(key, "_", "-") + "/callback"
		link, err := states.Issue(ctx, c, key, clients[key], redirect, now(clk))
		if err != nil {
			return apix.Output{}, mapError(err)
		}
		return apix.Output{Body: Document{"auth_url": link}}, nil
	}}
	return apix.Unit{Name: "task-oauth", Routes: []apix.Route{route}, Reasons: []apix.Reason{reasonStore, reasonInvalid}}
}
