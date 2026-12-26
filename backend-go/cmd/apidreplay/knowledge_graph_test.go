package apidreplay

import (
	"crypto/rand"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/insightstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestKnowledgeGraphPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, unpackCases(t, "knowledge-graph"), func(_ *testing.T, e env) apix.Unit {
		return insights.Unit(insightstore.New(e.Docs, e.Clock, rand.Text, e.Variables["MEMORY_V3_CURSOR_SECRET"], 10*time.Minute))
	}, func(d *apitest.Deps) { d.RecordsActivity = records })
}
