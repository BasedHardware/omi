package apidreplay

import (
	"bytes"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMessagingLinks(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/messaging-links", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store, err := integrationsstore.New(e.Docs, e.Redis)
		if err != nil {
			t.Fatal(err)
		}
		return integrations.UserUnit(integrationsstore.UserHandlers(store, e.Clock, func(key string) (string, bool) { value, ok := e.Variables[key]; return value, ok }))
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestMessagingSettings(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/messaging-settings", func(_ *testing.T, e env) apix.Unit {
		return integrationstail.SettingsUnit(integrationstailstore.Store{Docs: e.Docs})
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestMessagingProofs(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/messaging-proofs", func(_ *testing.T, e env) apix.Unit {
		seed := make([]byte, 24)
		for i := range seed {
			seed[i] = byte(i)
		}
		return integrationstail.ProofUnit(integrationsstore.ProofMinter(e.Docs, e.Clock, func(key string) (string, bool) { value, ok := e.Variables[key]; return value, ok }, bytes.NewReader(seed)))
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
