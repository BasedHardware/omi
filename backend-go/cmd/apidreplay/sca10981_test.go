package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userdatawritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestActionDeletePython(t *testing.T) {
	replay(t, "../../parity/corpus/action-delete", func(_ *testing.T, e env) apix.Unit {
		return userdatawrite.Unit(userdatawritestore.Store{Docs: e.Docs, Clock: e.Clock, Cache: e.Redis})
	})
}
