package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestHeldManifest(t *testing.T) {
	replay(t, "testdata/held-manifest", func(_ *testing.T, e env) apix.Unit {
		return synchttp.HeldManifest("dev", func(ctx context.Context, c apix.Call, limit int, capture float64, segment string) ([]synchttp.HeldJob, error) {
			rows, err := e.Docs.HeldManifest(ctx, c, "dev", limit, capture, segment)
			if err != nil {
				return nil, err
			}
			jobs := make([]synchttp.HeldJob, len(rows))
			for i, row := range rows {
				jobs[i] = synchttp.HeldJob{ID: row.Path, Data: row.Fields}
			}
			return jobs, nil
		}, nil)
	})
}
