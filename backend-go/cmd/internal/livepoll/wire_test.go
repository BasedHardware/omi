package livepoll

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestPollsRequireAdmission(t *testing.T) {
	s := New(nil, nil, clock.System{}, crypt.Codec{}, conversationviews.ListConfig{}, "")
	u := convwrite.Unit(s, s, s)
	for _, r := range u.Routes {
		if r.Policy.Deletion != apix.GateEnforced || r.Policy.Effect != apix.EffectMutation {
			t.Fatal(r.Pattern)
		}
	}
}
