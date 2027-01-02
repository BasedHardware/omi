package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/compat"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestCompat(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/compat", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		lookup := func(name string) (string, bool) { v, ok := e.Variables[name]; return v, ok }
		polls := livepoll.New(e.Docs, e.Redis, e.Clock, crypt.New(""), lookup, func() {})
		return compat.Unit(convwritestore.Episodes{Polls: polls}, redisLimiter{e.Redis})
	})
}
