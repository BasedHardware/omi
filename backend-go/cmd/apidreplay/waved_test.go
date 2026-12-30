package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestWavedPython(t *testing.T) {
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"wave-chat", chatSessionsUnit},
		{"wave-goals", goalReadsUnit},
		{"wave-legacy", candidateReadsUnit},
		{"wave-edge", func(_ *testing.T, e env) apix.Unit {
			return edge.Unit(edge.Ports{
				Flags:  edgestore.NewFlags(edgestore.FlagsConfig{}, e.Clock, e.Log),
				Trends: edgestore.NewTrends(e.Docs, e.Docs),
				Clock:  e.Clock,
				Config: edge.Config{FlagsMaxAge: edge.DefaultFlagsMaxAge},
			})
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			replay(t, "testdata/"+tc.name, tc.mount, func(deps *apitest.Deps) { deps.RecordsActivity = records })
		})
	}
}
