package appscatalog

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// RemovalStore deletes the owner's app and refreshes the affected listings.
type RemovalStore interface {
	RemoveApp(context.Context, apix.Call, string) (map[string]any, error)
	InvalidateApp(context.Context, apix.Call, string, bool, bool) error
}

// RemovalUnit preserves the Python delete and cache invalidation order.
func RemovalUnit(store RemovalStore) apix.Unit {
	p := policy(true, apix.EffectMutation)
	p.AuthActivity = apix.AuthWithActivityHooks
	handler := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		id := in.Path("app_id")
		row, err := store.RemoveApp(ctx, c, id)
		if err != nil {
			return apix.Output{}, managedError(err)
		}
		approved, ok := row["approved"]
		if !ok {
			return apix.Output{}, internalRefusal(reasonManagedMalformed)
		}
		if err = store.InvalidateApp(ctx, c, id, Present(approved), Present(row["is_popular"])); err != nil {
			return apix.Output{}, refused(err)
		}
		return apix.Output{Body: map[string]string{"status": "ok"}}, nil
	}
	return apix.Unit{Name: "app-removal", Reasons: Reasons(), Routes: []apix.Route{{Method: "DELETE", Pattern: "/v1/apps/{app_id}", Policy: p, Handle: handler}}}
}
