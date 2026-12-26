package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestImportJobsPython(t *testing.T) {
	replay(t, unpackCases(t, "import-jobs"), func(_ *testing.T, e env) apix.Unit {
		return integrationstail.JobUnit(integrationstailstore.Store{Docs: e.Docs})
	})
}
