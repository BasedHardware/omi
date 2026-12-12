package appswrite

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestPolicies(t *testing.T) {
	unit := Unit(Ports{})
	if len(unit.Routes) != 15 {
		t.Fatal(len(unit.Routes))
	}
	for _, r := range unit.Routes {
		if r.Policy.Effect != apix.EffectMutation || r.Policy.Deletion != apix.GateEnforced {
			t.Error(r.Pattern)
		}
	}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "user", Class: apix.AuthFirebaseUser}})
	_, err := unit.Routes[0].Handle(t.Context(), c, apix.Input{Query: func(string) []string { return nil }})
	if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 422 {
		t.Fatal(err)
	}
}

func TestRating(t *testing.T) {
	if avg, n := Rating(nil); avg != nil || n != 0 {
		t.Fatal("empty ratings")
	}
	avg, n := Rating(map[string]data{"x": {"score": -1.0}, "y": {"score": 99.0}, "z": {"score": "2.5"}})
	if n != 3 || *avg != 2.5 {
		t.Fatal(n, *avg)
	}
}
