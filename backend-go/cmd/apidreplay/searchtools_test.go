package apidreplay

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/searchtoolsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestSearchOverview(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/searchtools", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		views := conversationviews.New(e.Docs, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"))
		return searchtools.Unit(searchtoolsstore.Store{Budget: 24 * time.Second, Docs: e.Docs, Clock: e.Clock, Count: views.Count})
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
