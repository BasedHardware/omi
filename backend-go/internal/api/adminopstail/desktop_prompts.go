package adminopstail

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// PromptsName identifies the read-only subset that serves only GET /v2/desktop/prompts.
// The support, admin, job and write routes of this package stay unmounted.
const PromptsName = "desktop-prompts"

// PromptsPorts supplies the active desktop_prompts documents.
type PromptsPorts struct {
	Prompts interface {
		Prompts(context.Context, apix.Call) ([]Object, error)
	}
}

// PromptsDeclaration describes the subset unit without mounting it.
func PromptsDeclaration() apix.Unit { return promptsUnit(nil) }

// PromptsUnit mounts the subset with its one port.
func PromptsUnit(p PromptsPorts) (apix.Unit, error) {
	if p.Prompts == nil {
		return apix.Unit{}, errors.New("adminopstail: missing prompts port")
	}
	return promptsUnit(&p), nil
}

func promptsUnit(p *PromptsPorts) apix.Unit {
	i := slices.IndexFunc(inventory(), func(e endpoint) bool { return e.name == "prompts" })
	e := inventory()[i]
	r := apix.Route{Method: e.method, Pattern: e.path, Policy: e.policy()}
	if p != nil {
		r.Handle = e.handle(func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			docs, err := p.Prompts.Prompts(ctx, c)
			if err != nil {
				return apix.Output{}, err
			}
			return apix.Output{Status: 200, Body: Object{"prompts": prompts(docs, c.Tenant(), q.channel, q.build)}}, nil
		})
	}
	return apix.Unit{Name: PromptsName, Reasons: []apix.Reason{"ops_unavailable"}, Routes: []apix.Route{r}}
}
