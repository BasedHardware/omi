package integrationstailstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Disconnect clears credentials and removes the sync registry entry atomically.
func (s Store) Disconnect(ctx context.Context, c apix.Call, now time.Time) error {
	return s.integration(ctx, c, "x", fields{"connected": false, "access_token": "", "refresh_token": ""}, now)
}
