package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestImportReadsPython(t *testing.T) {
	replay(t, unpackCases(t, "import-reads"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store, err := integrationsstore.New(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		store.Clock = e.Clock
		return integrations.UserUnit(integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}))
	})
}
