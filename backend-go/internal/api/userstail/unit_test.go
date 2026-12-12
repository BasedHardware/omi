package userstail

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestPolicies(t *testing.T) {
	u := Unit(Ports{})
	if len(u.Routes) != 24 {
		t.Fatal(len(u.Routes))
	}
	apitest.CheckPolicies(t, u)
	apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
}

func TestSubscriptionLimits(t *testing.T) {
	zero := int64(0)
	v := Subscription{SecondsLimit: 600, Plan: object{"limits": object{}}, Allowance: &Allowance{Remaining: &zero}}
	v.project()
	if v.SecondsLimit != 600 {
		t.Fatal("unknown closed limit became unlimited")
	}
	v.Allowance.Remaining = nil
	v.project()
	if v.SecondsLimit != 0 || v.Plans == nil {
		t.Fatal("unlimited response")
	}
}
