package appscatalog

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// RemovalStore deletes the owner's app and refreshes the affected listings.
type RemovalStore interface {
	AvailableApp(context.Context, apix.Call, string) (map[string]any, error)
	RemoveApp(context.Context, apix.Call, string) error
	InvalidateApp(context.Context, apix.Call, string, bool, bool) error
}

// RemovalUnit preserves the Python delete and cache invalidation order.
func RemovalUnit(store RemovalStore) apix.Unit {
	p := policy(true, apix.EffectMutation)
	p.AuthActivity = apix.AuthWithActivityHooks
	handler := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		id := in.Path("app_id")
		row, err := store.AvailableApp(ctx, c, id)
		if err != nil {
			return apix.Output{}, refused(err)
		}
		if row == nil {
			return apix.Output{}, notFound()
		}
		owner, ok := row["uid"]
		if !ok {
			return apix.Output{}, internalRefusal(ReasonRecordMalformed)
		}
		if owner != c.Tenant() {
			return apix.Output{}, refusal(403, apix.ReasonForbidden, "You are not authorized to perform this action")
		}
		if err = store.RemoveApp(ctx, c, id); err != nil {
			return apix.Output{}, err
		}
		approved, ok := row["approved"]
		if !ok {
			return apix.Output{}, internalRefusal(ReasonRecordMalformed)
		}
		if err = store.InvalidateApp(ctx, c, id, present(approved), present(row["is_popular"])); err != nil {
			return apix.Output{}, refused(err)
		}
		return apix.Output{Body: map[string]string{"status": "ok"}}, nil
	}
	return apix.Unit{Name: "app-removal", Reasons: Reasons(), Routes: []apix.Route{{Method: "DELETE", Pattern: "/v1/apps/{app_id}", Policy: p, Handle: handler}}}
}
