package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/dreamcohortstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/dreamcohort"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDreamCohort(t *testing.T) {
	replay(t, "testdata/dream-cohort", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		enabled := dreamcohort.Enabled(e.Variables["DREAM_AGENT_ENABLED"], e.Variables["CAPTURE_COVERAGE_MODE"])
		return dreamcohort.Unit(dreamcohortstore.New(e.Docs, e.Clock, enabled))
	})
}
