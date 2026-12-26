package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMessagingLinksDisabled(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/messaging-links", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store, err := integrationsstore.New(e.Docs, e.Redis)
		if err != nil {
			t.Fatal(err)
		}
		return integrations.UserUnit(integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}, integrationsstore.Views{}))
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
