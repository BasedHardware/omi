package apidreplay

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/insightstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestWave9AWI(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"items", itemUnit},
		{"workstreams", func(_ *testing.T, e env) apix.Unit {
			s := workstreamstore.New(e.Docs, e.Clock, func() (string, error) { return mutationID(e), nil })
			return workstreams.Unit(workstreams.Ports{
				Focus: s, Attention: s, Events: s, Checkpoints: s, Artifacts: s,
			}, e.Clock)
		}},
		{"insights", func(_ *testing.T, e env) apix.Unit {
			s := insightstore.New(e.Docs, e.Clock, func() string { return mutationID(e) },
				e.Variables["MEMORY_V3_CURSOR_SECRET"], 10*time.Minute)
			return insights.Unit(s)
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/wave9-awi-"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}
