package taskintegrations

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Settings owns provider connection documents and the independent default.
type Settings interface {
	SetDefault(context.Context, apix.Call, string) error
	SaveConnection(context.Context, apix.Call, string, Document, time.Time) error
	DeleteConnection(context.Context, apix.Call, string) (bool, error)
}

// SettingsUnit mounts only the connection mutations, without provider calls.
func SettingsUnit(store Settings, clk clock.Clock) apix.Unit {
	const path = "/v1/task-integrations/{app_key}"
	write := policy(apix.EffectMutation, 1<<20)
	write.AuthActivity = apix.AuthWithActivityHooks
	remove := policy(apix.EffectMutation, apix.BodyNone)
	remove.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: "task-settings", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "PUT", Pattern: "/v1/task-integrations/default", Policy: write, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			d, err := connectionFields(in.Body)
			if err != nil {
				return apix.Output{}, err
			}
			raw, present := d["app_key"]
			if !present {
				return apix.Output{}, apix.Invalid(issue("missing", "body", "app_key", "Field required", d))
			}
			key, ok := raw.(string)
			if !ok {
				return apix.Output{}, apix.Invalid(issue("string_type", "body", "app_key", "Input should be a valid string", raw))
			}
			return apix.Output{Body: Document{"default_app": key}}, store.SetDefault(ctx, c, key)
		}},
		{Method: "PUT", Pattern: path, Policy: write, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			d, err := connectionData(in.Body)
			if err != nil {
				return apix.Output{}, err
			}
			key := in.Path("app_key")
			return apix.Output{Body: Document{"status": "ok", "app_key": key}}, store.SaveConnection(ctx, c, key, d, now(clk))
		}},
		{Method: "DELETE", Pattern: path, Policy: remove, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			found, err := store.DeleteConnection(ctx, c, in.Path("app_key"))
			if err != nil {
				return apix.Output{}, err
			}
			if !found {
				return apix.Output{}, refuse(404, reasonMissing, "Task integration not found")
			}
			return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}, nil
		}},
	}}
}

func connectionFields(body []byte) (Document, error) {
	if len(body) == 0 {
		return nil, apix.Invalid(issue("missing", "body", "", "Field required", nil))
	}
	raw, err := rawBody(body)
	if err != nil {
		return nil, err
	}
	if raw == nil {
		return nil, apix.Invalid(issue("missing", "body", "", "Field required", nil))
	}
	d, ok := raw.(map[string]any)
	if !ok {
		return nil, apix.Invalid(issue("model_attributes_type", "body", "", "Input should be a valid dictionary or object to extract fields from", raw))
	}
	return d, nil
}

func connectionData(body []byte) (Document, error) {
	raw, err := connectionFields(body)
	if err != nil {
		return nil, err
	}
	d := Document{}
	var issues []apix.Issue
	if v, present := raw["connected"]; present {
		if connected, ok := Bool(v); ok {
			d["connected"] = connected
		} else if _, ok := v.(string); ok {
			issues = append(issues, issue("bool_parsing", "body", "connected", "Input should be a valid boolean, unable to interpret input", v))
		} else {
			issues = append(issues, issue("bool_type", "body", "connected", "Input should be a valid boolean", v))
		}
	}
	for _, key := range []string{"access_token", "refresh_token", "user_gid", "workspace_gid", "workspace_name", "project_gid", "project_name", "default_list_id", "default_list_title", "user_id", "team_id", "team_name", "space_id", "space_name", "list_id", "list_name"} {
		v, present := raw[key]
		if !present {
			continue
		}
		if v == nil {
			switch key {
			case "access_token", "refresh_token", "user_gid", "user_id":
				continue
			default:
				d[key] = nil
			}
		} else if text, ok := v.(string); ok {
			d[key] = text
		} else {
			issues = append(issues, issue("string_type", "body", key, "Input should be a valid string", v))
		}
	}
	if len(issues) > 0 {
		return nil, apix.Invalid(issues...)
	}
	return d, nil
}
