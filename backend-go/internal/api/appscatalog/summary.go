package appscatalog

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// SummaryIDs stores the global conversation-summary selection.
type SummaryIDs interface {
	SummaryApps(context.Context, apix.Call) ([]string, error)
	ChangeSummary(context.Context, apix.Call, string, bool) (bool, error)
}

// SummaryUnit preserves the Redis helper's empty and unchanged results on failure.
func SummaryUnit(store SummaryIDs) apix.Unit {
	read := policy(false, apix.EffectPureRead)
	read.Auth = []apix.AuthClass{apix.AuthAdminKey}
	read.Surface = apix.SurfaceAdmin
	write := read
	write.Effect = apix.EffectMutation
	list := func(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
		ids, err := store.SummaryApps(ctx, c)
		if err != nil || ids == nil {
			ids = []string{}
		}
		return apix.Output{Body: map[string][]string{"app_ids": ids}}, nil
	}
	change := func(add bool) apix.HandlerFunc {
		return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			id := in.Path("app_id")
			changed, err := store.ChangeSummary(ctx, c, id, add)
			message := "App " + id
			switch {
			case add && (err != nil || !changed):
				message += " already exists in conversation summary apps"
			case add:
				message += " added to conversation summary apps"
			case err != nil || !changed:
				return apix.Output{}, refusal(404, ReasonAppNotFound, message+" not found in conversation summary apps")
			default:
				message += " removed from conversation summary apps"
			}
			return apix.Output{Body: map[string]string{"status": "ok", "message": message}}, nil
		}
	}
	const path = "/v1/summary-app-ids"
	return apix.Unit{Name: "app-summary", Reasons: []apix.Reason{ReasonAppNotFound}, Routes: []apix.Route{
		{Method: "GET", Pattern: path, Policy: read, Handle: list},
		{Method: "POST", Pattern: path + "/{app_id}", Policy: write, Handle: change(true)},
		{Method: "DELETE", Pattern: path + "/{app_id}", Policy: write, Handle: change(false)},
	}}
}
