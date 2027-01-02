package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMemoryReviewPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "memory-review-writes"), func(_ *testing.T, e env) apix.Unit {
		return memories.ReviewQueueUnit(memorystore.Queue{Store: memorystore.New(e.Docs), Clock: e.Clock})
	}, func(d *apitest.Deps) {
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}
