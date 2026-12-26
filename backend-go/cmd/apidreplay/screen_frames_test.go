package apidreplay

import (
	"crypto/rand"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScreenFrames(t *testing.T) {
	replay(t, "../../internal/api/screenframes/testdata/parity", func(_ *testing.T, e env) apix.Unit {
		s := screenframestore.Store{Docs: e.Docs, Redis: e.Redis, Clock: e.Clock}
		return screenframes.Unit(screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, NewID: rand.Text})
	})
}
