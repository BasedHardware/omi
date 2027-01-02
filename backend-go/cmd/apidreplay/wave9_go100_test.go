package apidreplay

import (
	"context"
	"crypto/rand"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/insightstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestWave9Go100(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"wave9-action-items", itemUnit},
		{"wave9-desktop", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			u, err := desktop.New(desktop.Config{}, nil, func(key string) bool {
				_, ok := e.Variables[key]
				return ok
			})
			if err != nil {
				t.Fatal(err)
			}
			return u
		}},
		{"wave9-edge", func(_ *testing.T, e env) apix.Unit {
			return edge.Unit(edge.Ports{Clock: e.Clock})
		}},
		{"wave9-held-manifest", wave9HeldManifest},
		{"wave9-insights", func(_ *testing.T, e env) apix.Unit {
			return insights.Unit(insightstore.New(e.Docs, e.Clock, rand.Text, "", 0))
		}},
		{"wave9-staged-tasks", candidateReadsUnit},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}

// Use the same Firestore page and deferred-job scan as cmd/apid, without metrics.
func wave9HeldManifest(_ *testing.T, e env) apix.Unit {
	stage := e.Variables["OMI_ENV_STAGE"]
	read := func(ctx context.Context, c apix.Call, limit int, capture float64, segment string) ([]synchttp.HeldJob, error) {
		rows, err := e.Docs.HeldManifest(ctx, c, stage, limit, capture, segment)
		if err != nil {
			return nil, err
		}
		jobs := make([]synchttp.HeldJob, len(rows))
		for i, row := range rows {
			jobs[i] = synchttp.HeldJob{ID: row.Path, Data: row.Fields}
		}
		return jobs, nil
	}
	page := synchttp.AvailableHeldPage(read, e.Clock.Now, func(int, float64, bool) {})
	return synchttp.HeldManifest(stage, page, nil)
}
