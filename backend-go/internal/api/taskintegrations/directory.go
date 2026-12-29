package taskintegrations

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Directory reads the account’s provider selectors.
type Directory interface {
	Directory(context.Context, apix.Call, string, string, string) ([]Document, error)
}

// ClickUpUnit exposes the app’s directory selectors with refusal tracking.
func ClickUpUnit(source Directory) apix.Unit {
	route := directoryRoutes(source, "clickup")
	return apix.Unit{Name: "task-clickup", Reasons: Reasons(), Routes: []apix.Route{route("teams", ""), route("spaces", "team_id"), route("lists", "space_id")}}
}

// AsanaUnit requires a write fence because reads can rotate the connection.
func AsanaUnit(source Directory) apix.Unit {
	route := directoryRoutes(source, "asana")
	return apix.Unit{Name: "task-asana", Reasons: Reasons(), Routes: []apix.Route{route("workspaces", ""), route("projects", "workspace_gid")}}
}

func directoryRoutes(source Directory, provider string) func(string, string) apix.Route {
	p := policy(apix.EffectMutation, apix.BodyNone)
	p.AuthActivity = apix.AuthWithActivityHooks
	return func(kind, param string) apix.Route {
		path := "/v1/task-integrations/" + provider + "/" + kind
		if param != "" {
			path += "/{" + param + "}"
		}
		return apix.Route{Method: "GET", Pattern: path, Policy: p, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			var id string
			if param != "" {
				id = in.Path(param)
			}
			rows, err := source.Directory(ctx, c, provider, kind, id)
			return apix.Output{Body: Document{kind: rows}}, err
		}}
	}
}
