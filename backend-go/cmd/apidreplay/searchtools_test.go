package apidreplay

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/searchtoolsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestSearchOverview(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "searchtools"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return searchtools.OverviewUnit(searchtoolsstore.Tiles{Budget: 24 * time.Second, Docs: e.Docs, Clock: e.Clock})
	}, func(deps *apitest.Deps) {
		deps.RecordsActivity = records
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}
