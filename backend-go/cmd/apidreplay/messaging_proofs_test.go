package apidreplay

import (
	"bytes"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMessagingProofs(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "messaging-proofs"), func(_ *testing.T, e env) apix.Unit {
		seed := make([]byte, 24)
		for i := range seed {
			seed[i] = byte(i)
		}
		return integrationstail.ProofUnit(integrationsstore.ProofMinter(e.Docs, e.Clock, func(key string) (string, bool) { value, ok := e.Variables[key]; return value, ok }, bytes.NewReader(seed)))
	}, func(deps *apitest.Deps) {
		deps.RecordsActivity = records
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}
