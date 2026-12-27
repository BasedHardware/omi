package taskintegrations

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// TaskCreator posts one task through an owner's configured integration.
type TaskCreator interface {
	CreateExternal(context.Context, apix.Call, string, Document) (Document, error)
}

// ProviderUnit preserves the provider's application-level failures in a 200 response.
func ProviderUnit(store TaskCreator) apix.Unit {
	p := policy(apix.EffectMutation, 1<<20, "Content-Type")
	p.AuthActivity = apix.AuthWithActivityHooks
	route := apix.Route{Method: "POST", Pattern: "/v1/task-integrations/{app_key}/tasks", Policy: p, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		d, err := apix.ModelObject(in)
		if err != nil {
			return apix.Output{}, err
		}
		var issues []apix.Issue
		for _, key := range []string{"title", "description", "due_date"} {
			v, ok := d[key]
			if key != "title" && v == nil {
				continue
			}
			if !ok {
				issues = append(issues, issue("missing", "body", key, "Field required", d))
			} else if _, valid := v.(string); !valid {
				issues = append(issues, issue("string_type", "body", key, "Input should be a valid string", v))
			}
		}
		if len(issues) > 0 {
			return apix.Output{}, apix.Invalid(issues...)
		}
		result, err := store.CreateExternal(ctx, c, in.Path("app_key"), d)
		return apix.Output{Body: result}, err
	}}
	return apix.Unit{Name: "task-provider", Routes: []apix.Route{route}, Reasons: Reasons()}
}
