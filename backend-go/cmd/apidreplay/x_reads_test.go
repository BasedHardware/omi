package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestXReads(t *testing.T) {
	replay(t, "../../internal/api/integrations/testdata/x-reads", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		s, err := integrationsstore.New(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		return integrations.UserUnit(integrationsstore.Bind(s, nil, integrationsstore.ChannelConfig{}))
	})
}
