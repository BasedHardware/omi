package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestIntegrationState(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "../../parity/port_goldens/integration-state", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store, err := integrationsstore.New(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		u := integrations.UserUnit(integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}))
		u.Routes = append(u.Routes, integrations.Writes(store, e.Clock).Routes...)
		return u
	}, func(d *apitest.Deps) { d.RecordsActivity = records })
}
