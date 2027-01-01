package searchtools

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestOverviewAdmission(t *testing.T) {
	p := OverviewUnit(nil).Routes[0].Policy
	if p.Effect != apix.EffectPureRead || p.Deletion != apix.GateEnforced || len(p.Auth) != 2 {
		t.Fatal(p)
	}
}
