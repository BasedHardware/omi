package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestImportJobsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "import-jobs"), func(_ *testing.T, e env) apix.Unit {
		return integrationstail.JobUnit(integrationstailstore.Store{Docs: e.Docs})
	}, func(d *apitest.Deps) {
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}
