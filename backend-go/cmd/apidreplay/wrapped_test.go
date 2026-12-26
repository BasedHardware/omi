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

func TestWrappedStatus(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/wrapped", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return insights.Unit(insightstore.New(e.Docs, e.Clock, rand.Text, "apidreplay-secret-0123456789abcdef0123", time.Hour))
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
