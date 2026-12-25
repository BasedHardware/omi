package apix_test

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestFirstPartyReadPolicy(t *testing.T) {
	t.Parallel()
	auth := []apix.AuthClass{apix.AuthFirebaseUser}
	rate := apix.NoRateLimit()
	p := apix.FirstPartyReadPolicy(apix.DomainMemories, auth, rate)
	auth[0] = apix.AuthNone
	if p.Auth[0] != apix.AuthFirebaseUser || p.RateLimit != rate || p.DataDomain != apix.DomainMemories || p.Deletion != apix.GateEnforced || p.MaxBodyBytes != apix.BodyNone || p.Surface != apix.SurfaceFirstPartyApp || p.Timeout != apix.TimeoutDefault {
		t.Fatalf("%+v", p)
	}
	if err := newServer(t).server.MountReadOnly(unitOf(route("GET", "/read", p, echo)), nil); err != nil {
		t.Fatal(err)
	}
}

func TestNoInputJSON(t *testing.T) {
	t.Parallel()
	failure := errors.New("failed")
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	for _, want := range []error{nil, failure} {
		h := apix.NoInputJSON(func(ctx context.Context, c apix.Call) (string, error) {
			if ctx != t.Context() || c != call {
				t.Error("request changed")
			}
			return "value", want
		})
		got, err := h(t.Context(), call, apix.Input{})
		if !errors.Is(err, want) || (want == nil && got.Body != "value") || (want != nil && got.Body != nil) {
			t.Fatalf("%+v %v", got, err)
		}
	}
}
