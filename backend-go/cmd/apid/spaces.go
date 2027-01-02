package main

import (
	"context"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskspacestail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) spaces() (apix.Unit, error) {
	_, enabled := reviewSettings()
	return taskspacestail.SpacesUnit(taskspacestail.Spaces{
		Enabled: enabled,
		Secret:  []byte(os.Getenv("ENCRYPTION_SECRET")),
		Limits:  b,
	}), nil
}

// SnapshotLimit charges the start or continuation policy chosen after token validation.
func (b *batch) SnapshotLimit(ctx context.Context, c apix.Call, limit apix.RateLimit) (apix.Count, error) {
	return b.Take(ctx, limit, c.Tenant())
}
