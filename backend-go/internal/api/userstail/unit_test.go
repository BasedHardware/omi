package userstail

import (
	"context"
	"errors"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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

type accountStub struct{}

func (accountStub) Control(context.Context, apix.Call) (map[string]any, error) {
	return map[string]any{}, nil
}

func (accountStub) Deletion(context.Context, apix.Call) (Deletion, error) {
	return Deletion{}, errors.New("unavailable")
}

func TestAccountReads(t *testing.T) {
	declared := AccountReadsDeclaration()
	live, err := AccountReadsUnit(AccountReadsPorts{Control: accountStub{}, Deletion: accountStub{}})
	if err != nil {
		t.Fatal(err)
	}
	var got []string
	for i, r := range live.Routes {
		d := declared.Routes[i]
		if r.Method != d.Method || r.Pattern != d.Pattern || r.Policy.Effect != d.Policy.Effect || r.Policy.AuthActivity != apix.AuthReadOnly || d.Policy.AuthActivity != apix.AuthReadOnly {
			t.Fatal(r.Pattern, d.Pattern)
		}
		// None is one of byok.py's recovery paths, so the BYOK fence validates each.
		if r.Policy.Effect != apix.EffectPureRead || r.Policy.BYOK != apix.BYOKValidate {
			t.Fatal(r.Pattern, r.Policy.Effect, r.Policy.BYOK)
		}
		got = append(got, r.Method+" "+r.Pattern)
	}
	if want := "GET /v1/account/cutover/control,GET /v1/users/deletion-status"; strings.Join(got, ",") != want || len(declared.Routes) != len(live.Routes) || live.Name != "account-reads" {
		t.Fatal(got)
	}
	if _, err = AccountReadsUnit(AccountReadsPorts{}); err == nil {
		t.Fatal("missing port accepted")
	}
	apitest.CheckPolicies(t, live)
	kit := apitest.Open(t, live, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	// Any failed read is Python's retryable 503.
	req := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/users/deletion-status", nil)
	req.Header.Set("Authorization", apitest.Bearer("owner"))
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, req)
	if w.Code != 503 || w.Body.String() != `{"detail":"Could not read account deletion status. Please retry."}` {
		t.Fatal(w.Code, w.Body)
	}
}
