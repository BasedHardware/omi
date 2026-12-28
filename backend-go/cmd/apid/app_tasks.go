package main

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) appTasks() (apix.Unit, error) {
	return appscatalog.TaskUnit(b.appCatalogStore()), nil
}

func (b *batch) configureRouteAuth(auth apix.Authenticators, names []string) {
	b.configureMCPAuth(auth, names)
	if slices.Contains(names, "app-notification") || slices.Contains(names, "app-tasks") {
		auth[apix.AuthDevAPIKey] = appsstore.AppAuth{Store: b.appCatalogStore(), Developer: auth[apix.AuthDevAPIKey]}
	}
}

func appScope(next func(context.Context, string, string) (context.Context, func(int))) func(context.Context, string, string) (context.Context, func(int)) {
	return func(ctx context.Context, method, pattern string) (context.Context, func(int)) {
		ctx, done := next(ctx, method, pattern)
		if pattern == "/v2/integrations/{app_id}/notification" || pattern == "/v2/integrations/{app_id}/tasks" {
			ctx = appsstore.AppContext(ctx)
		}
		return ctx, done
	}
}
